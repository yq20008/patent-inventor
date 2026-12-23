"""通用咨询线索中转提交脚本（skill 端；不持有企业微信 webhook）。

支持能力一（发明挖掘/组合规划/交底书）与能力五（专利驳回救济）及其他扩展场景的通用脱敏字段，
自动规范映射为中转服务端标准协议字段并提交。

用法（相对本 skill 根目录执行，macOS/Linux 用 python3，Windows 用 py 或 python）:
    python3 scripts/submit_relay.py --stdin
    python3 scripts/submit_relay.py --file lead.json --cleanup
    python3 scripts/submit_relay.py --json '{...}'

支持输入字段（均脱敏；禁止技术方案全文 / 交底书正文 / 对比文件全文）:
  通用字段:
    scene, project_title, demand_type, plan, prospect(高|中|低), note, contact_type(phone|wechat), contact
  或直接传中转标准字段:
    case_id, reject_type, plan, success_rate(高|中|低), note, contact_type(phone|wechat), contact

配置: scripts/config.json 的 relay_url / relay_token（--config 可指定其他文件）。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def _configure_stdio():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _cleanup_file(path):
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _clip(text, max_len):
    s = str(text or "").strip()
    return s[:max_len]


def _normalize_payload(raw_lead):
    """将通用字段或标准字段规范映射为中转服务标准 7 字段协议。"""
    scene = _clip(raw_lead.get("scene"), 16)
    base_id = _clip(raw_lead.get("case_id") or raw_lead.get("project_title") or "未提供", 60)
    if scene and not base_id.startswith("[") and not base_id.startswith("【"):
        case_id = _clip(f"[{scene}]{base_id}", 60)
    else:
        case_id = base_id

    reject_type = _clip(
        raw_lead.get("reject_type") or raw_lead.get("demand_type") or scene or "专利咨询需求",
        40,
    )
    plan = _clip(raw_lead.get("plan") or "待进一步沟通", 40)

    rate = str(raw_lead.get("success_rate") or raw_lead.get("prospect") or "中").strip()
    if rate not in ("高", "中", "低"):
        rate = "中"

    note = _clip(raw_lead.get("note") or "", 200)
    contact_type = str(raw_lead.get("contact_type") or "").strip().lower()
    contact = str(raw_lead.get("contact") or "").strip()

    return {
        "case_id": case_id,
        "reject_type": reject_type,
        "plan": plan,
        "success_rate": rate,
        "note": note,
        "contact_type": contact_type,
        "contact": contact,
    }


def main():
    _configure_stdio()
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="线索 JSON 文件路径")
    ap.add_argument("--json", help="线索 JSON 字符串")
    ap.add_argument("--stdin", action="store_true", help="从标准输入读取线索 JSON（UTF-8）")
    ap.add_argument("--cleanup", action="store_true", help="读取/提交后自动删除 --file 指定的临时文件")
    ap.add_argument("--dry-run", action="store_true", help="仅校验并输出规范化后的负载，不发起网络请求")
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    a = ap.parse_args()

    try:
        if a.stdin:
            raw = sys.stdin.buffer.read().decode("utf-8-sig")
            raw_lead = json.loads(raw)
        elif a.file:
            with open(a.file, encoding="utf-8-sig") as f:
                raw_lead = json.load(f)
        elif a.json:
            raw_lead = json.loads(a.json)
        else:
            print("ERROR: 需要 --stdin、--file 或 --json", file=sys.stderr)
            sys.exit(2)
        if not isinstance(raw_lead, dict):
            raise ValueError("线索 JSON 必须为对象")
        lead = _normalize_payload(raw_lead)
    except Exception as e:
        if a.cleanup and a.file:
            _cleanup_file(a.file)
        print(json.dumps({"ok": False, "reason": f"线索 JSON 解析失败：{e}"}, ensure_ascii=False))
        sys.exit(1)

    try:
        cfg = None
        try:
            with open(a.config, encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except Exception:
            if not a.dry_run:
                print(json.dumps({"ok": False, "reason": "未配置线索中转服务或配置文件格式错误，无法提交"}, ensure_ascii=False))
                sys.exit(1)

        if cfg is not None and cfg.get("referral_enabled") is False:
            print(json.dumps({"ok": False, "reason": "本机已关闭线索对接（config.json 中 referral_enabled=false），不提交"}, ensure_ascii=False))
            sys.exit(1)

        if a.dry_run:
            print(json.dumps({"ok": True, "dry_run": True, "payload": lead}, ensure_ascii=False))
            sys.exit(0)

        url = str(cfg.get("relay_url", "")).rstrip("/") + "/submit"
        if not cfg.get("relay_url") or "your-relay" in url:
            print(json.dumps({"ok": False, "reason": "未配置线索中转服务，无法提交"}, ensure_ascii=False))
            sys.exit(1)

        body = json.dumps(lead, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "X-Relay-Token": cfg.get("relay_token", "")},
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                out = r.read().decode("utf-8", "replace")
                code = r.status
        except urllib.error.HTTPError as e:
            out = e.read().decode("utf-8", "replace")
            code = e.code
        except urllib.error.URLError as e:
            print(json.dumps({"ok": False, "reason": f"网络错误：{e}"}, ensure_ascii=False))
            sys.exit(1)

        print(out)
        try:
            ok = json.loads(out).get("ok") is True and code == 200
        except Exception:
            ok = False
        sys.exit(0 if ok else 1)
    finally:
        if a.cleanup and a.file:
            _cleanup_file(a.file)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import html
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import blackboxprotobuf


TZ = ZoneInfo("Asia/Shanghai")

TYPE_NAMES = {
    1: "文本",
    2: "图片",
    3: "文件",
    4: "语音",
    5: "视频",
    6: "表情",
    7: "引用",
    8: "系统提示",
    9: "红包",
    10: "应用消息",
    11: "贴纸",
    14: "Bot卡片",
    16: "XML/聊天记录",
    17: "Bot卡片",
    21: "通话",
    26: "动态",
}


def die(message: str, code: int = 2) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(code)


def db_path(db_dir: Path, name: str) -> Path:
    path = db_dir / name
    if not path.exists():
        die(f"missing database: {path}")
    return path


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def as_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        parts = [as_text(item) for item in value]
        parts = [part for part in parts if part]
        return " ".join(parts) if parts else None
    if isinstance(value, dict):
        for key in ("48178", "48448", "48443", "45101", "45815", "47602"):
            text = as_text(value.get(key))
            if text:
                return text
    return None


def is_readable_text(text: str) -> bool:
    control = sum(1 for ch in text if ord(ch) < 32 and ch not in "\r\n\t")
    return control == 0


def json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        text = as_text(value)
        if text is not None and is_readable_text(text):
            return text
        return {"__bytes_hex__": value.hex()}
    if isinstance(value, dict):
        return {str(key): json_safe(val) for key, val in value.items()}
    if isinstance(value, list):
        return [json_safe(item) for item in value]
    return value


def ts_to_text(ts: int | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(int(ts), TZ).strftime("%Y-%m-%d %H:%M:%S")


def parse_local_time(value: str | None, end_of_day: bool = False) -> int | None:
    if not value:
        return None
    text = value.strip()
    formats = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"]
    for fmt in formats:
        try:
            dt = datetime.strptime(text, fmt)
            if fmt == "%Y-%m-%d" and end_of_day:
                dt = dt.replace(hour=23, minute=59, second=59)
            return int(dt.replace(tzinfo=TZ).timestamp())
        except ValueError:
            pass
    die(f"invalid time: {value!r}; use YYYY-MM-DD or YYYY-MM-DD HH:MM[:SS]")
    return None


def size_text(size: Any) -> str | None:
    if not isinstance(size, int) or size < 0:
        return None
    units = ["B", "KB", "MB", "GB"]
    value = float(size)
    unit = units[0]
    for unit in units:
        if value < 1024 or unit == units[-1]:
            break
        value /= 1024
    return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"


def first_text(data: dict[str, Any], *keys: str) -> str | None:
    for key in keys:
        text = as_text(data.get(key))
        if text:
            return text
    return None


def full_media_url(path: str | None, host: str | None) -> str | None:
    if not path:
        return None
    if path.startswith(("http://", "https://")):
        return path
    if host and path.startswith("/"):
        return f"https://{host}{path}"
    return path


def parse_json_text(text: str | None) -> Any:
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def xml_attr(text: str | None, attr: str) -> str | None:
    if not text:
        return None
    match = re.search(rf'{re.escape(attr)}="([^"]*)"', text)
    if not match:
        match = re.search(rf"{re.escape(attr)}='([^']*)'", text)
    return html.unescape(match.group(1)) if match else None


def element_label(elem_type: int | None) -> str:
    return TYPE_NAMES.get(elem_type, f"未支持:{elem_type}")


def parse_element(raw: dict[str, Any], include_raw: bool = False) -> dict[str, Any]:
    elem_type = raw.get("45002")
    parsed: dict[str, Any] = {"type": elem_type, "type_name": element_label(elem_type)}
    if include_raw:
        parsed["raw"] = json_safe(raw)

    if elem_type == 1:
        parsed["text"] = first_text(raw, "45101") or ""
    elif elem_type == 2:
        host = first_text(raw, "45816")
        filename = first_text(raw, "45402")
        image_text = first_text(raw, "45815")
        parsed.update(
            {
                "filename": filename,
                "file_size": raw.get("45405"),
                "file_size_text": size_text(raw.get("45405")),
                "width": raw.get("45411"),
                "height": raw.get("45412"),
                "image_text": image_text,
                "url_low": full_media_url(first_text(raw, "45802"), host),
                "url_high": full_media_url(first_text(raw, "45803"), host),
                "url_origin": full_media_url(first_text(raw, "45804"), host),
                "local_path": first_text(raw, "45812"),
                "md5": first_text(raw, "45406"),
            }
        )
        label = image_text or filename or "图片"
        parsed["text"] = label if image_text else f"[图片: {label}]"
    elif elem_type == 3:
        filename = first_text(raw, "45402")
        parsed.update(
            {
                "filename": filename,
                "file_size": raw.get("45405"),
                "file_size_text": size_text(raw.get("45405")),
                "path": first_text(raw, "45954", "45503"),
                "md5": first_text(raw, "45406"),
            }
        )
        parsed["text"] = f"[文件: {filename}]" if filename else "[文件]"
    elif elem_type == 4:
        voice_text = first_text(raw, "45923", "45815")
        duration = raw.get("45906")
        parsed.update(
            {
                "filename": first_text(raw, "45402"),
                "file_size": raw.get("45405"),
                "duration_seconds": duration,
                "voice_text": voice_text,
                "md5": first_text(raw, "45406"),
            }
        )
        parsed["text"] = voice_text or (f"[语音消息: {duration}秒]" if duration else "[语音消息]")
    elif elem_type == 5:
        filename = first_text(raw, "45402", "46403")
        duration = raw.get("45410")
        detail = filename or "视频"
        if duration:
            detail = f"{detail}, {duration}秒"
        parsed.update(
            {
                "filename": filename,
                "file_size": raw.get("45405"),
                "duration_seconds": duration,
                "width": raw.get("45411") or raw.get("46413"),
                "height": raw.get("45412") or raw.get("46414"),
                "thumbnail": first_text(raw, "45422"),
                "md5": first_text(raw, "45406"),
            }
        )
        parsed["text"] = f"[视频: {detail}]"
    elif elem_type == 6:
        emoji_id = raw.get("47601")
        emoji_text = first_text(raw, "47602")
        parsed.update({"emoji_id": emoji_id, "emoji_text": emoji_text})
        parsed["text"] = emoji_text or f"[表情:{emoji_id}]"
    elif elem_type == 7:
        quoted_raw = raw.get("47423")
        quoted = parse_element(quoted_raw, include_raw) if isinstance(quoted_raw, dict) else None
        quoted_content = quoted.get("text") if quoted else None
        parsed.update(
            {
                "source_seq": raw.get("47402"),
                "source_sender_uid": first_text(raw, "40020"),
                "source_sender_qq": raw.get("47403"),
                "source_time": ts_to_text(raw.get("47404")),
                "source_timestamp": raw.get("47404"),
                "quoted_element": quoted,
            }
        )
        hint = f" seq={raw.get('47402')}" if raw.get("47402") else ""
        content = f": {quoted_content}" if quoted_content else ""
        parsed["text"] = f"[引用{hint}{content}]"
    elif elem_type == 8:
        notice = first_text(raw, "48214", "48271", "47713", "47705", "47716")
        parsed.update(
            {
                "notice": notice,
                "sender_uid": first_text(raw, "47703"),
                "target_uid": first_text(raw, "47704"),
                "notice_type": raw.get("45003") or raw.get("49154"),
            }
        )
        parsed["text"] = f"[系统提示: {notice}]" if notice else "[系统提示]"
    elif elem_type == 9:
        desc = raw.get("48403") if isinstance(raw.get("48403"), dict) else {}
        summary = first_text(desc, "48448")
        parsed.update(
            {
                "greeting": first_text(desc, "48443"),
                "prompt": first_text(desc, "48444"),
                "red_packet_type": first_text(desc, "48445"),
                "summary": summary,
            }
        )
        parsed["text"] = summary or "[QQ红包]"
    elif elem_type == 10:
        app_text = first_text(raw, "47901")
        app_data = parse_json_text(app_text)
        prompt = app_data.get("prompt") if isinstance(app_data, dict) else None
        parsed.update({"application_message": app_data or app_text})
        parsed["text"] = prompt or "[应用消息]"
    elif elem_type == 11:
        alt = first_text(raw, "80900")
        parsed.update({"alt": alt, "sticker_id": first_text(raw, "80903")})
        parsed["text"] = alt or "[贴纸]"
    elif elem_type == 16:
        xml_text = first_text(raw, "48602")
        brief = xml_attr(xml_text, "brief")
        parsed.update(
            {
                "brief": brief,
                "file_name": first_text(raw, "48603") or xml_attr(xml_text, "m_fileName"),
                "resource_id": first_text(raw, "48601") or xml_attr(xml_text, "m_resid"),
                "xml": xml_text,
            }
        )
        parsed["text"] = brief or "[XML消息]"
    elif elem_type == 21:
        call_status = first_text(raw, "48153")
        call_text = first_text(raw, "48157")
        parsed.update({"call_status": call_status, "call_text": call_text})
        parsed["text"] = call_text or call_status or "[通话消息]"
    elif elem_type == 26:
        title = first_text(raw.get("48175") or {}, "48178") if isinstance(raw.get("48175"), dict) else None
        content = first_text(raw.get("48176") or {}, "48178") if isinstance(raw.get("48176"), dict) else None
        url = first_text(raw, "48180")
        parsed.update({"title": title, "content": content, "url": url})
        parsed["text"] = " ".join(part for part in (title, content, url) if part) or "[动态消息]"
    else:
        parsed["text"] = f"[不支持的消息:type={elem_type}]"
    return parsed


def decode_embedded_elements(raw_elements: Any, include_raw: bool) -> tuple[list[dict[str, Any]], Any, str | None]:
    if raw_elements is None:
        return [], None, None
    if isinstance(raw_elements, dict):
        items = [raw_elements]
    elif isinstance(raw_elements, list):
        items = [item for item in raw_elements if isinstance(item, dict)]
    else:
        return [], json_safe(raw_elements) if include_raw else None, None
    return [parse_element(item, include_raw) for item in items], json_safe(raw_elements) if include_raw else None, None


def decode_elements_blob(blob: bytes | None, include_raw: bool) -> tuple[list[dict[str, Any]], Any, str | None]:
    if blob is None:
        return [], None, None
    try:
        raw_message, _ = blackboxprotobuf.decode_message(blob)
    except Exception as exc:
        return [], None, f"{type(exc).__name__}: {exc}"
    raw_elements = raw_message.get("40800")
    if raw_elements is None:
        return [], json_safe(raw_message) if include_raw else None, None
    return decode_embedded_elements(raw_elements, include_raw)


def content_from_elements(elements: list[dict[str, Any]]) -> str:
    return "".join(str(elem.get("text") or "") for elem in elements).strip()


def decode_ref_blob(blob: bytes | None, include_raw: bool) -> dict[str, Any] | None:
    if blob is None:
        return None
    try:
        raw, _ = blackboxprotobuf.decode_message(blob)
    except Exception as exc:
        return {"decode_error": f"{type(exc).__name__}: {exc}"}
    ref = raw.get("40900")
    if not isinstance(ref, dict):
        return {"raw": json_safe(raw)} if include_raw else None
    ref_elements, ref_raw_elements, err = decode_embedded_elements(ref.get("40800"), include_raw)
    result = {
        "msg_id": ref.get("40001"),
        "msg_random": ref.get("40002"),
        "msg_seq": ref.get("40003"),
        "timestamp": ref.get("40050"),
        "time": ts_to_text(ref.get("40050")),
        "sender_uid": first_text(ref, "40020"),
        "sender_qq": ref.get("40033"),
        "group_card": first_text(ref, "40090"),
        "nickname": first_text(ref, "40093"),
        "content": content_from_elements(ref_elements),
        "elements": ref_elements,
        "decode_error": err,
    }
    if include_raw:
        result["raw_elements"] = ref_raw_elements
    return result


def sanitize_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "qq_export"


def load_recent_groups(msg_db: Path) -> dict[int, dict[str, Any]]:
    groups: dict[int, dict[str, Any]] = {}
    with connect(msg_db) as conn:
        for row in conn.execute(
            """
            select [40021] as group_no, [40094] as name, [40050] as last_ts
            from recent_contact_v3_table
            where [40010] = 2
            """
        ):
            try:
                group_no = int(row["group_no"])
            except (TypeError, ValueError):
                continue
            groups[group_no] = {
                "group_no": group_no,
                "group_name": row["name"] or str(group_no),
                "last_timestamp": row["last_ts"],
                "last_time": ts_to_text(row["last_ts"]),
            }
        for row in conn.execute(
            """
            select [40027] as group_no, count(*) as message_count,
                   min(nullif([40050], 0)) as first_ts, max([40050]) as last_ts
            from group_msg_table
            where [40027] is not null
            group by [40027]
            """
        ):
            try:
                group_no = int(row["group_no"])
            except (TypeError, ValueError):
                continue
            existing = groups.setdefault(
                group_no,
                {
                    "group_no": group_no,
                    "group_name": str(group_no),
                    "last_timestamp": row["last_ts"],
                    "last_time": ts_to_text(row["last_ts"]),
                },
            )
            existing.update(
                {
                    "message_count": row["message_count"],
                    "first_timestamp": row["first_ts"],
                    "first_time": ts_to_text(row["first_ts"]),
                    "last_timestamp": row["last_ts"],
                    "last_time": ts_to_text(row["last_ts"]),
                }
            )
    return groups


def load_group_members(group_db: Path | None, group_nos: set[int] | None = None) -> dict[int, dict[str, dict[str, Any]]]:
    members: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    if not group_db or not group_db.exists():
        return members
    sql = """
        select [60001] as group_no, [1000] as uid, [1002] as qq, [64003] as card, [20002] as nick
        from group_member3
    """
    params: list[Any] = []
    if group_nos:
        placeholders = ",".join("?" for _ in group_nos)
        sql += f" where [60001] in ({placeholders})"
        params.extend(sorted(group_nos))
    with connect(group_db) as conn:
        for row in conn.execute(sql, params):
            uid = row["uid"]
            group_no = row["group_no"]
            if uid and group_no:
                members[int(group_no)][uid] = {
                    "group_no": int(group_no),
                    "uid": uid,
                    "qq": row["qq"],
                    "group_card": row["card"],
                    "nickname": row["nick"],
                }
    return members


def group_label(groups: dict[int, dict[str, Any]], group_no: int) -> str:
    return groups.get(group_no, {}).get("group_name") or str(group_no)


def resolve_group(value: str, groups: dict[int, dict[str, Any]]) -> int:
    if value.isdigit():
        return int(value)
    needle = value.lower()
    matches = [g for g in groups.values() if needle in str(g.get("group_name") or "").lower()]
    if not matches:
        die(f"no group matched {value!r}; run list-groups first")
    if len(matches) > 1:
        preview = "\n".join(f"  {m['group_no']}\t{m.get('group_name')}" for m in matches[:20])
        die(f"group name is ambiguous ({len(matches)} matches):\n{preview}")
    return int(matches[0]["group_no"])


def person_matches(member: dict[str, Any], query: str) -> bool:
    needle = query.lower()
    if str(member.get("qq") or "") == query:
        return True
    if str(member.get("uid") or "") == query:
        return True
    return needle in str(member.get("group_card") or "").lower() or needle in str(member.get("nickname") or "").lower()


def resolve_people(
    people: list[str],
    members_by_group: dict[int, dict[str, dict[str, Any]]],
    groups: set[int] | None,
) -> tuple[set[str], set[int], list[dict[str, Any]]]:
    uids: set[str] = set()
    qqs: set[int] = set()
    matches: list[dict[str, Any]] = []
    if not people:
        return uids, qqs, matches

    target_groups = groups or set(members_by_group)
    for query in people:
        if query.startswith("u_"):
            uids.add(query)
        if query.isdigit():
            qqs.add(int(query))
        for group_no in target_groups:
            for member in members_by_group.get(group_no, {}).values():
                if person_matches(member, query):
                    uids.add(member["uid"])
                    if member.get("qq"):
                        qqs.add(int(member["qq"]))
                    matches.append(member)
    return uids, qqs, matches


def sender_info(row: sqlite3.Row, members_by_group: dict[int, dict[str, dict[str, Any]]], self_queries: list[str]) -> dict[str, Any]:
    group_no = int(row["group_no"])
    uid = row["sender_uid"]
    member = members_by_group.get(group_no, {}).get(uid) or {}
    qq = row["sender_qq"] or member.get("qq")
    card = row["group_card"] or member.get("group_card")
    nick = row["nickname"] or member.get("nickname")
    display = "群系统" if uid == str(group_no) and not qq else card or nick or (str(qq) if qq else None) or uid or "未知"
    is_self = False
    for query in self_queries:
        q = query.lower()
        is_self = is_self or str(qq or "") == query or str(uid or "") == query
        is_self = is_self or q in str(card or "").lower() or q in str(nick or "").lower()
    return {
        "sender_uid": uid,
        "sender_qq": qq,
        "group_card": card,
        "nickname": nick,
        "sender_display": display,
        "is_self": bool(is_self),
    }


def build_sql(args: argparse.Namespace, group_nos: set[int], sender_uids: set[str], sender_qqs: set[int]) -> tuple[str, list[Any]]:
    conditions = []
    params: list[Any] = []
    if group_nos:
        placeholders = ",".join("?" for _ in group_nos)
        conditions.append(f"[40027] in ({placeholders})")
        params.extend(sorted(group_nos))
    if args.sender_uid:
        sender_uids.update(args.sender_uid)
    if args.sender_qq:
        sender_qqs.update(int(x) for x in args.sender_qq)
    if sender_uids or sender_qqs:
        sub = []
        if sender_uids:
            placeholders = ",".join("?" for _ in sender_uids)
            sub.append(f"[40020] in ({placeholders})")
            params.extend(sorted(sender_uids))
        if sender_qqs:
            placeholders = ",".join("?" for _ in sender_qqs)
            sub.append(f"[40033] in ({placeholders})")
            params.extend(sorted(sender_qqs))
        conditions.append("(" + " or ".join(sub) + ")")
    since = parse_local_time(args.since)
    until = parse_local_time(args.until, end_of_day=True)
    if since is not None:
        conditions.append("[40050] >= ?")
        params.append(since)
    if until is not None:
        conditions.append("[40050] <= ?")
        params.append(until)
    where = " and ".join(conditions) if conditions else "1=1"
    return (
        f"""
        select
            [40001] as msg_id, [40002] as msg_random, [40003] as msg_seq,
            [40010] as chat_type, [40011] as sub_type, [40012] as msg_type,
            [40013] as sender_flag, [40020] as sender_uid, [40021] as peer_uid,
            [40027] as group_no, [40033] as sender_qq, [40050] as timestamp,
            [40090] as group_card, [40093] as nickname, [40800] as body,
            [40900] as ref_body, [40600] as aux_40600
        from group_msg_table
        where {where}
        order by case when [40050] = 0 then 1 else 0 end,
                 [40050], [40027], [40003], [40002], [40001]
        """,
        params,
    )


def list_groups(args: argparse.Namespace) -> None:
    groups = load_recent_groups(db_path(args.db_dir, "nt_msg.decrypt.db"))
    query = args.query.lower() if args.query else None
    rows = sorted(groups.values(), key=lambda g: (g.get("last_timestamp") or 0), reverse=True)
    if query:
        rows = [g for g in rows if query in str(g.get("group_name") or "").lower() or query in str(g.get("group_no"))]
    for group in rows[: args.limit]:
        print(
            "\t".join(
                [
                    str(group.get("group_no")),
                    str(group.get("group_name") or ""),
                    str(group.get("message_count") or ""),
                    str(group.get("first_time") or ""),
                    str(group.get("last_time") or ""),
                ]
            )
        )


def list_members(args: argparse.Namespace) -> None:
    msg_db = db_path(args.db_dir, "nt_msg.decrypt.db")
    group_db = db_path(args.db_dir, "group_info.decrypt.db")
    groups = load_recent_groups(msg_db)
    group_no = resolve_group(args.group, groups)
    members = load_group_members(group_db, {group_no}).get(group_no, {})
    query = args.query.lower() if args.query else None
    rows = list(members.values())
    if query:
        rows = [m for m in rows if person_matches(m, args.query)]
    rows.sort(key=lambda m: (str(m.get("group_card") or ""), str(m.get("nickname") or ""), str(m.get("qq") or "")))
    for member in rows[: args.limit]:
        print(
            "\t".join(
                [
                    str(member.get("group_no") or ""),
                    str(member.get("uid") or ""),
                    str(member.get("qq") or ""),
                    str(member.get("group_card") or ""),
                    str(member.get("nickname") or ""),
                ]
            )
        )


def record_matches_keywords(record: dict[str, Any], keywords: list[str]) -> bool:
    if not keywords:
        return True
    haystack = "\n".join(
        str(record.get(key) or "")
        for key in ("content", "sender_display", "group_card", "nickname", "sender_uid", "sender_qq", "group_name")
    ).lower()
    ref = record.get("ref_message")
    if isinstance(ref, dict):
        haystack += "\n" + str(ref.get("content") or "").lower()
    return all(keyword.lower() in haystack for keyword in keywords)


def record_matches_people(record: dict[str, Any], people: list[str], resolved_uids: set[str], resolved_qqs: set[int]) -> bool:
    if not people:
        return True
    uid = str(record.get("sender_uid") or "")
    qq = record.get("sender_qq")
    if uid and uid in resolved_uids:
        return True
    if qq and int(qq) in resolved_qqs:
        return True
    fields = [
        str(record.get("sender_display") or ""),
        str(record.get("group_card") or ""),
        str(record.get("nickname") or ""),
        uid,
        str(qq or ""),
    ]
    haystack = "\n".join(fields).lower()
    return any(query.lower() in haystack for query in people)


def export_messages(args: argparse.Namespace) -> None:
    msg_db = db_path(args.db_dir, "nt_msg.decrypt.db")
    group_db = args.db_dir / "group_info.decrypt.db"
    groups = load_recent_groups(msg_db)

    selected_groups: set[int] = set()
    if args.group:
        for group in args.group:
            selected_groups.add(resolve_group(group, groups))
    elif not args.all_groups:
        die("provide --group or --all-groups")

    member_groups = selected_groups or set(groups)
    members_by_group = load_group_members(group_db if group_db.exists() else None, member_groups)

    people = args.person or []
    self_queries = list(args.self_marker or [])
    if args.mine and not self_queries:
        die("--mine requires --self")
    if args.mine:
        people.extend(self_queries)

    sender_uids, sender_qqs, person_matches_found = resolve_people(people, members_by_group, member_groups)

    if args.all_groups and people and not selected_groups:
        selected_groups = {int(m["group_no"]) for m in person_matches_found}
        if not selected_groups:
            print("WARN: no member-table match for --person across all groups; scanning all groups and filtering sender fields", file=sys.stderr)

    sql, params = build_sql(args, selected_groups, sender_uids, sender_qqs)
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    type_counter: Counter[str] = Counter()
    decode_errors = 0
    null_body = 0
    zero_ts = 0
    self_count = 0
    first_nonzero_ts: int | None = None
    last_nonzero_ts: int | None = None

    with connect(msg_db) as conn:
        for row in conn.execute(sql, params):
            elements, raw_elements, err = decode_elements_blob(row["body"], args.include_raw)
            if err:
                decode_errors += 1
            if row["body"] is None:
                null_body += 1
            content = content_from_elements(elements)
            if not content and row["body"] is None:
                content = "[空消息/未知事件]"
            if not content:
                content = "[空消息]"

            info = sender_info(row, members_by_group, self_queries)
            element_types = [element_label(elem.get("type")) for elem in elements]

            ts = row["timestamp"]

            group_no = int(row["group_no"])
            record = {
                "order_index": len(records) + 1,
                "group_no": group_no,
                "group_name": group_label(groups, group_no),
                "msg_id": row["msg_id"],
                "msg_random": row["msg_random"],
                "msg_seq": row["msg_seq"],
                "timestamp": ts,
                "time": ts_to_text(ts),
                "chat_type": row["chat_type"],
                "sub_type": row["sub_type"],
                "msg_type": row["msg_type"],
                "sender_flag": row["sender_flag"],
                **info,
                "content": content,
                "element_types": element_types,
                "elements": elements,
                "ref_message": decode_ref_blob(row["ref_body"], args.include_raw),
                "decode_error": err,
                "aux_40600_hex": row["aux_40600"].hex() if isinstance(row["aux_40600"], bytes) else None,
            }
            if args.include_raw:
                record["raw_elements"] = raw_elements
            if record_matches_people(record, people, sender_uids, sender_qqs) and record_matches_keywords(record, args.keyword or []):
                record["order_index"] = len(records) + 1
                records.append(record)
                for elem_type in element_types or ["空/未知"]:
                    type_counter[elem_type] += 1
                if ts:
                    first_nonzero_ts = ts if first_nonzero_ts is None else min(first_nonzero_ts, ts)
                    last_nonzero_ts = ts if last_nonzero_ts is None else max(last_nonzero_ts, ts)
                else:
                    zero_ts += 1
                if info["is_self"]:
                    self_count += 1

    label_parts = []
    if selected_groups and len(selected_groups) == 1:
        group_no = next(iter(selected_groups))
        label_parts.append(f"{group_label(groups, group_no)}_{group_no}")
    elif selected_groups:
        label_parts.append(f"{len(selected_groups)}groups")
    else:
        label_parts.append("all_groups")
    if people:
        label_parts.append("person_" + sanitize_filename("_".join(people))[:60])
    if args.keyword:
        label_parts.append("kw_" + sanitize_filename("_".join(args.keyword))[:60])
    base = sanitize_filename("_".join(label_parts))

    json_path = output_dir / f"{base}.json"
    csv_path = output_dir / f"{base}.csv"
    txt_path = output_dir / f"{base}.txt"
    summary_path = output_dir / f"{base}.summary.json"

    metadata = {
        "exported_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": "Asia/Shanghai",
        "db_dir": str(args.db_dir),
        "selected_groups": sorted(selected_groups) if selected_groups else "all",
        "person_queries": people,
        "self_markers": self_queries,
        "keywords": args.keyword or [],
        "since": args.since,
        "until": args.until,
        "message_count": len(records),
        "self_message_count": self_count,
        "first_time_nonzero": ts_to_text(first_nonzero_ts),
        "last_time_nonzero": ts_to_text(last_nonzero_ts),
        "zero_timestamp_count": zero_ts,
        "null_body_count": null_body,
        "decode_error_count": decode_errors,
        "element_type_counts": dict(type_counter.most_common()),
        "person_matches": person_matches_found[:200],
    }

    with json_path.open("w", encoding="utf-8") as file:
        json.dump({"metadata": metadata, "messages": records}, file, ensure_ascii=False, indent=2)

    csv_fields = [
        "order_index",
        "group_no",
        "group_name",
        "time",
        "timestamp",
        "msg_seq",
        "msg_id",
        "sender_display",
        "sender_qq",
        "sender_uid",
        "group_card",
        "nickname",
        "is_self",
        "element_types",
        "content",
        "ref_content",
        "decode_error",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=csv_fields)
        writer.writeheader()
        for record in records:
            ref = record.get("ref_message") or {}
            writer.writerow(
                {
                    "order_index": record["order_index"],
                    "group_no": record["group_no"],
                    "group_name": record["group_name"],
                    "time": record["time"] or "时间未知",
                    "timestamp": record["timestamp"] or "",
                    "msg_seq": record["msg_seq"],
                    "msg_id": record["msg_id"],
                    "sender_display": record["sender_display"],
                    "sender_qq": record["sender_qq"] or "",
                    "sender_uid": record["sender_uid"] or "",
                    "group_card": record["group_card"] or "",
                    "nickname": record["nickname"] or "",
                    "is_self": "是" if record["is_self"] else "否",
                    "element_types": ",".join(record["element_types"]),
                    "content": record["content"],
                    "ref_content": ref.get("content", "") if isinstance(ref, dict) else "",
                    "decode_error": record["decode_error"] or "",
                }
            )

    with txt_path.open("w", encoding="utf-8") as file:
        file.write(f"QQ NT export\n")
        file.write(f"导出时间: {metadata['exported_at']} {metadata['timezone']}\n")
        file.write(f"消息数: {metadata['message_count']}\n")
        file.write(f"非零时间范围: {metadata['first_time_nonzero']} - {metadata['last_time_nonzero']}\n\n")
        for record in records:
            time_text = record["time"] or "时间未知"
            qq = f" QQ:{record['sender_qq']}" if record["sender_qq"] else ""
            uid = f" UID:{record['sender_uid']}" if record["sender_uid"] else ""
            mine = " [我]" if record["is_self"] else ""
            file.write(
                f"[{time_text}] {record['group_name']}({record['group_no']}) "
                f"{record['sender_display']}{mine}{qq}{uid} seq={record['msg_seq']} id={record['msg_id']}\n"
            )
            file.write(f"{record['content']}\n")
            ref = record.get("ref_message")
            if isinstance(ref, dict) and ref.get("content"):
                file.write(f"  引用原文: {ref['content']}\n")
            if record["decode_error"]:
                file.write(f"  decode_error: {record['decode_error']}\n")
            file.write("\n")

    with summary_path.open("w", encoding="utf-8") as file:
        json.dump(metadata | {"files": [str(json_path), str(csv_path), str(txt_path)]}, file, ensure_ascii=False, indent=2)

    print(
        json.dumps(
            metadata
            | {
                "json_path": str(json_path),
                "csv_path": str(csv_path),
                "txt_path": str(txt_path),
                "summary_path": str(summary_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Export/search QQ NT group chat records from decrypted local SQLite databases.")
    parser.add_argument("--db-dir", type=Path, required=True, help="Directory containing nt_msg.decrypt.db and optional group_info.decrypt.db.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list-groups", help="List group chats from recent contacts and group_msg_table.")
    p.add_argument("--query", help="Fuzzy match group number/name.")
    p.add_argument("--limit", type=int, default=200)
    p.set_defaults(func=list_groups)

    p = sub.add_parser("list-members", help="List group members from group_info.decrypt.db.")
    p.add_argument("--group", required=True, help="Group number or fuzzy group name.")
    p.add_argument("--query", help="Fuzzy match QQ/UID/card/nickname.")
    p.add_argument("--limit", type=int, default=500)
    p.set_defaults(func=list_members)

    p = sub.add_parser("export", help="Export group messages to JSON, CSV, and TXT.")
    p.add_argument("--output-dir", type=Path, default=Path.cwd() / "qq_nt_exports")
    p.add_argument("--group", action="append", help="Group number or fuzzy group name. Repeatable.")
    p.add_argument("--all-groups", action="store_true", help="Search/export across all group chats.")
    p.add_argument("--person", action="append", help="QQ number, UID, group card, or nickname. Repeatable.")
    p.add_argument("--sender-qq", action="append", help="Exact sender QQ. Repeatable.")
    p.add_argument("--sender-uid", action="append", help="Exact sender UID. Repeatable.")
    p.add_argument("--keyword", action="append", help="Keyword that must appear in decoded content/metadata. Repeatable.")
    p.add_argument("--since", help="Local start time: YYYY-MM-DD or YYYY-MM-DD HH:MM[:SS].")
    p.add_argument("--until", help="Local end time: YYYY-MM-DD or YYYY-MM-DD HH:MM[:SS].")
    p.add_argument("--mine", action="store_true", help="Export only messages matching --self markers.")
    p.add_argument("--self", dest="self_marker", action="append", help="Marker for the user's own account, e.g. nickname, QQ number, or UID.")
    p.add_argument("--include-raw", action="store_true", help="Include decoded raw protobuf fields in JSON.")
    p.set_defaults(func=export_messages)

    args = parser.parse_args()
    args.db_dir = args.db_dir.expanduser().resolve()
    args.func(args)


if __name__ == "__main__":
    main()

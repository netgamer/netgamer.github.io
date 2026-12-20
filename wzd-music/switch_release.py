#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WZD Music 발매 원클릭 스위치 — wzd-music/release-config.json 하나만 수정한다(코드 수정 없음).

사용 예 (발매일 2026-12-29, wzd-music/ 폴더 안에서):
  python3 switch_release.py status
  python3 switch_release.py on \\
      --spotify       "https://open.spotify.com/track/..." \\
      --apple-music   "https://music.apple.com/kr/album/..." \\
      --youtube-music "https://music.youtube.com/watch?v=..." \\
      --melon         "https://www.melon.com/song/detail.htm?songId=..." \\
      --genie         "https://www.genie.co.kr/detail/songInfo?xgnm=..." \\
      --flo           "https://www.music-flo.com/detail/track/..." \\
      --audio-url     "https://.../preview.mp3"
  python3 switch_release.py on --audio-url "https://.../preview.mp3"   # 미리듣기만 먼저
  python3 switch_release.py set --spotify "https://open.spotify.com/track/..."   # URL만 교체(상태 유지)
  python3 switch_release.py preview --embed-url "https://www.youtube.com/embed/..." --title "내 마음 같지 않네요 — 미리듣기"
  python3 switch_release.py off        # 발매 전으로 되돌리기(URL은 유지)
  python3 switch_release.py check      # JSON·URL 검증만 (기록 변경 없음)

공통 옵션:
  --config PATH   release-config.json 경로 (기본: 이 스크립트 옆 release-config.json)
  --dry-run       파일을 쓰지 않고 바뀔 내용만 출력
  --no-backup     백업 파일을 남기지 않음 (기본: 시스템 임시 폴더/wzd-music-release-backups/)
  --backup-dir P  백업 폴더 지정
  --json          status/check 결과를 JSON으로 출력

동작 규칙:
  - released=true 가 되면 wzd-music/index.html 이 release-config.json 을 읽어
    스트리밍 버튼·미리듣기 플레이어·D-DAY/발매 완료 배지로 즉시 전환한다.
  - released=false(기본)이면 페이지는 지금의 "발매 전 D-day" 화면 그대로다.
  - on 은 스트리밍 URL 또는 미리듣기 URL이 최소 1개 있어야 한다(--force 로 무시 가능).
  - URL은 https만 허용하고 플랫폼별 공식 도메인을 검사한다(spotify→open.spotify.com 등).
  - 수정은 임시 파일에 쓴 뒤 원자적으로 교체하며, 변경 전 JSON을 백업한다.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

SCHEMA = "wzd-music-release-config/v1"
RELEASE_DATE = "2026-12-29"
KST = datetime.timezone(datetime.timedelta(hours=9))

PLATFORM_ORDER = ["spotify", "apple_music", "youtube_music", "melon", "genie", "flo"]
PLATFORM_LABEL = {
    "spotify": "Spotify",
    "apple_music": "Apple Music",
    "youtube_music": "YouTube Music",
    "melon": "Melon",
    "genie": "Genie",
    "flo": "FLO",
}
PLATFORM_HOSTS = {
    "spotify": ("open.spotify.com", "spotify.com", "spotify.link"),
    "apple_music": ("music.apple.com", "itunes.apple.com"),
    "youtube_music": ("music.youtube.com", "youtube.com", "www.youtube.com", "youtu.be"),
    "melon": ("melon.com", "www.melon.com", "kko.to"),
    "genie": ("genie.co.kr", "www.genie.co.kr", "genie.com"),
    "flo": ("music-flo.com", "www.music-flo.com", "flo.tv"),
}
AUDIO_EXT = (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac")
EMBED_HOSTS = (
    "youtube.com", "www.youtube.com", "youtube-nocookie.com", "www.youtube-nocookie.com",
    "open.spotify.com", "music.apple.com", "soundcloud.com", "w.soundcloud.com",
    "melon.com", "www.melon.com", "genie.co.kr", "www.genie.co.kr", "music-flo.com", "www.music-flo.com",
)
OPT_MAP = {
    "spotify": "spotify",
    "apple_music": "apple_music",
    "youtube_music": "youtube_music",
    "melon": "melon",
    "genie": "genie",
    "flo": "flo",
}


class ConfigError(Exception):
    pass


def die(msg: str, code: int = 2) -> "None":
    print("ERROR: " + msg, file=sys.stderr)
    raise SystemExit(code)


def default_config_path() -> Path:
    return Path(__file__).resolve().parent / "release-config.json"


def host_allowed(host: str, allowed) -> bool:
    host = (host or "").lower()
    for h in allowed:
        if host == h or host.endswith("." + h):
            return True
    return False


def check_url(kind: str, url: str) -> list:
    """URL 검증 → 문제 목록(빈 목록이면 통과). kind: 플랫폼 key | 'audio' | 'embed'."""
    problems = []
    s = (url or "").strip()
    if not s:
        return problems
    if not re.match(r"^https://", s, re.I):
        problems.append("https:// 로 시작해야 합니다: " + s[:80])
        return problems
    try:
        u = urlparse(s)
    except Exception:
        problems.append("URL 형식이 아닙니다: " + s[:80])
        return problems
    if not u.netloc:
        problems.append("호스트가 없습니다: " + s[:80])
        return problems
    if " " in s:
        problems.append("URL에 공백이 있습니다: " + s[:80])
    host = (u.hostname or "").lower()
    if kind in PLATFORM_HOSTS and not host_allowed(host, PLATFORM_HOSTS[kind]):
        problems.append(
            "%s 도메인이 아닙니다(%s) — 허용: %s" % (PLATFORM_LABEL[kind], host, ", ".join(PLATFORM_HOSTS[kind]))
        )
    return problems


def url_warnings(kind: str, url: str) -> list:
    warns = []
    s = (url or "").strip()
    if not s:
        return warns
    if kind == "audio":
        path = urlparse(s).path.lower()
        if not path.endswith(AUDIO_EXT):
            warns.append("미리듣기 audio_url 확장자가 %s 가 아닙니다: %s" % ("/".join(AUDIO_EXT), path[-40:] or "(없음)"))
    if kind == "embed":
        host = (urlparse(s).hostname or "").lower()
        if not host_allowed(host, EMBED_HOSTS):
            warns.append("미리듣기 embed_url 호스트(%s)가 일반적인 임베드 제공자가 아닙니다" % host)
    return warns


def load_config(path: Path) -> dict:
    if not path.exists():
        die("release-config.json 이 없습니다: %s" % path)
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        die("JSON 파싱 실패: %s (%s)" % (path, e))
    if not isinstance(cfg, dict):
        die("JSON 최상위가 객체가 아닙니다: %s" % path)
    return cfg


def validate_config(cfg: dict) -> tuple:
    """(errors, warnings) 반환."""
    errors, warns = [], []
    if cfg.get("schema") != SCHEMA:
        errors.append("schema 값이 %r (기대: %r)" % (cfg.get("schema"), SCHEMA))
    if cfg.get("release_date") != RELEASE_DATE:
        errors.append("release_date 가 %r (페이지 RELEASE_DATE=%s 와 일치해야 함)" % (cfg.get("release_date"), RELEASE_DATE))
    if not isinstance(cfg.get("released"), bool):
        errors.append("released 는 true/false 불리언이어야 합니다 (현재: %r)" % (cfg.get("released"),))
    plats = cfg.get("platforms")
    if not isinstance(plats, dict):
        errors.append("platforms 객체가 없습니다")
        plats = {}
    for key in PLATFORM_ORDER:
        p = plats.get(key)
        if not isinstance(p, dict):
            errors.append("platforms.%s 항목이 없습니다" % key)
            continue
        url = p.get("url", "")
        if not isinstance(url, str):
            errors.append("platforms.%s.url 은 문자열이어야 합니다" % key)
            continue
        errors.extend(check_url(key, url))
        warns.extend(url_warnings(key, url))
    for key in plats:
        if key not in PLATFORM_ORDER:
            warns.append("알 수 없는 platform key: %s (무시됨)" % key)
    pv = cfg.get("preview")
    if not isinstance(pv, dict):
        errors.append("preview 객체가 없습니다")
        pv = {}
    for key in ("audio_url", "embed_url"):
        url = pv.get(key, "")
        if not isinstance(url, str):
            errors.append("preview.%s 은 문자열이어야 합니다" % key)
            continue
        errors.extend(check_url("audio" if key == "audio_url" else "embed", url))
        warns.extend(url_warnings("audio" if key == "audio_url" else "embed", url))
    if isinstance(cfg.get("released"), bool) and cfg.get("released"):
        active = [k for k in PLATFORM_ORDER if isinstance(plats.get(k), dict) and (plats[k].get("url") or "").strip()]
        has_pv = bool((pv.get("audio_url") or "").strip() or (pv.get("embed_url") or "").strip())
        if not active and not has_pv:
            warns.append("released=true 이지만 스트리밍 URL·미리듣기 URL이 모두 비어 있습니다(버튼은 '준비 중'으로 표시됩니다)")
    return errors, warns


def now_kst_iso() -> str:
    return datetime.datetime.now(KST).replace(microsecond=0).isoformat()


def active_summary(cfg: dict) -> list:
    lines = []
    plats = cfg.get("platforms") or {}
    for key in PLATFORM_ORDER:
        p = plats.get(key) or {}
        url = (p.get("url") or "").strip()
        lines.append("  %-14s %s" % (PLATFORM_LABEL[key], url if url else "— (준비 중)"))
    pv = cfg.get("preview") or {}
    lines.append("  %-14s %s" % ("preview audio", (pv.get("audio_url") or "").strip() or "—"))
    lines.append("  %-14s %s" % ("preview embed", (pv.get("embed_url") or "").strip() or "—"))
    return lines


def print_status(cfg: dict, path: Path) -> None:
    print("release-config : %s" % path)
    print("schema         : %s" % cfg.get("schema"))
    print("release_date   : %s" % cfg.get("release_date"))
    print("released       : %s  %s" % (str(bool(cfg.get("released"))).lower(),
                                        "→ 발매 모드(스트리밍·미리듣기·발매 배지)" if cfg.get("released") else "→ 발매 전 화면(기본)"))
    print("updated_at     : %s" % cfg.get("updated_at"))
    print("platforms / preview:")
    for line in active_summary(cfg):
        print(line)


def backup_file(path: Path, backup_dir: str | None) -> Path | None:
    if not path.exists():
        return None
    bdir = Path(backup_dir) if backup_dir else Path(tempfile.gettempdir()) / "wzd-music-release-backups"
    try:
        bdir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now(KST).strftime("%Y%m%d-%H%M%S")
        dst = bdir / ("%s.%s.json" % (path.stem, stamp))
        n = 1
        while dst.exists():
            n += 1
            dst = bdir / ("%s.%s-%d.json" % (path.stem, stamp, n))
        shutil.copy2(path, dst)
        return dst
    except Exception as e:  # noqa: BLE001
        print("WARN: 백업 실패(%s) — 계속 진행" % e, file=sys.stderr)
        return None


def write_config(path: Path, cfg: dict, *, dry_run: bool, no_backup: bool, backup_dir: str | None) -> bool:
    """변경이 있으면 백업 후 원자적 저장. 변경 여부 반환."""
    new_text = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    old_text = path.read_text(encoding="utf-8") if path.exists() else ""
    if new_text == old_text:
        print("NO_CHANGE: release-config.json 변경 없음")
        return False
    if dry_run:
        print("DRY-RUN: release-config.json 은 수정하지 않았습니다 (아래는 바뀔 상태)")
        return True
    bak = None if no_backup else backup_file(path, backup_dir)
    if bak:
        print("backup         : %s" % bak)
    tmp = path.with_name(path.name + ".tmp.%d" % os.getpid())
    try:
        tmp.write_text(new_text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    print("WROTE          : %s" % path)
    return True


def apply_platform_args(cfg: dict, args) -> list:
    """플랫폼/미리듣기 인자를 cfg에 반영 → 변경 설명 목록 반환."""
    changes = []
    plats = cfg.setdefault("platforms", {})
    for key in PLATFORM_ORDER:
        attr = "url_" + key
        if hasattr(args, attr):
            val = getattr(args, attr)
            if val is not None:
                val = val.strip()
                probs = check_url(key, val)
                if probs:
                    die("; ".join(probs))
                p = plats.setdefault(key, {"label": PLATFORM_LABEL[key], "url": ""})
                if p.get("url", "") != val:
                    changes.append("%s: %r → %r" % (key, p.get("url", ""), val))
                    p["url"] = val
                p.setdefault("label", PLATFORM_LABEL[key])
    clears = []
    for c in (getattr(args, "clear", None) or []):
        for k in c.split(","):
            k = k.strip()
            if k:
                clears.append(k)
    for k in clears:
        if k not in PLATFORM_ORDER:
            die("--clear: 알 수 없는 플랫폼 %r (가능: %s)" % (k, ", ".join(PLATFORM_ORDER)))
        p = plats.setdefault(k, {"label": PLATFORM_LABEL[k], "url": ""})
        if p.get("url", ""):
            changes.append("%s: %r → '' (비움)" % (k, p.get("url", "")))
            p["url"] = ""
    pv = cfg.setdefault("preview", {"audio_url": "", "embed_url": "", "title": ""})
    if getattr(args, "clear_preview", False):
        for k in ("audio_url", "embed_url"):
            if pv.get(k):
                changes.append("preview.%s: %r → ''" % (k, pv.get(k)))
                pv[k] = ""
    if getattr(args, "audio_url", None) is not None:
        val = args.audio_url.strip()
        probs = check_url("audio", val)
        if probs:
            die("; ".join(probs))
        for w in url_warnings("audio", val):
            print("WARN: " + w, file=sys.stderr)
        if pv.get("audio_url", "") != val:
            changes.append("preview.audio_url: %r → %r" % (pv.get("audio_url", ""), val))
            pv["audio_url"] = val
            if val and pv.get("embed_url"):
                changes.append("preview.embed_url 비움(audio 우선)")
                pv["embed_url"] = ""
    if getattr(args, "embed_url", None) is not None:
        val = args.embed_url.strip()
        probs = check_url("embed", val)
        if probs:
            die("; ".join(probs))
        for w in url_warnings("embed", val):
            print("WARN: " + w, file=sys.stderr)
        if pv.get("embed_url", "") != val:
            changes.append("preview.embed_url: %r → %r" % (pv.get("embed_url", ""), val))
            pv["embed_url"] = val
            if val and pv.get("audio_url"):
                changes.append("preview.audio_url 비움(embed 사용)")
                pv["audio_url"] = ""
    if getattr(args, "preview_title", None) is not None:
        val = args.preview_title.strip()
        if pv.get("title", "") != val:
            changes.append("preview.title: %r → %r" % (pv.get("title", ""), val))
            pv["title"] = val
    return changes


def add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", default=None, help="release-config.json 경로 (기본: 스크립트 옆)")
    p.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 바뀔 내용만 출력")
    p.add_argument("--no-backup", action="store_true", help="백업 파일을 남기지 않음")
    p.add_argument("--backup-dir", default=None, help="백업 폴더 지정")
    p.add_argument("--json", action="store_true", help="status/check 를 JSON으로 출력")


def add_url_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--spotify", dest="url_spotify", default=None, metavar="URL")
    p.add_argument("--apple-music", "--apple_music", dest="url_apple_music", default=None, metavar="URL")
    p.add_argument("--youtube-music", "--youtube_music", dest="url_youtube_music", default=None, metavar="URL")
    p.add_argument("--melon", dest="url_melon", default=None, metavar="URL")
    p.add_argument("--genie", dest="url_genie", default=None, metavar="URL")
    p.add_argument("--flo", dest="url_flo", default=None, metavar="URL")
    p.add_argument("--clear", action="append", default=None, metavar="PLATFORM[,PLATFORM]",
                   help="해당 플랫폼 URL을 비움 (예: --clear melon)")
    p.add_argument("--audio-url", default=None, metavar="URL", help="미리듣기 오디오(mp3 등) URL")
    p.add_argument("--embed-url", default=None, metavar="URL", help="미리듣기 임베드(iframe) URL")
    p.add_argument("--preview-title", default=None, metavar="TEXT", help="미리듣기 라벨 문구")
    p.add_argument("--clear-preview", action="store_true", help="미리듣기 URL 비움")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="switch_release.py",
        description="WZD Music 발매 원클릭 스위치 — release-config.json 만 수정해 발매 모드로 전환합니다.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = ap.add_subparsers(dest="cmd")

    p_status = sub.add_parser("status", help="현재 상태 출력")
    add_common(p_status)

    p_check = sub.add_parser("check", help="JSON·URL 검증 (기록 변경 없음)")
    add_common(p_check)

    p_set = sub.add_parser("set", help="스트리밍/미리듣기 URL만 교체 (released 상태는 유지)")
    add_common(p_set); add_url_args(p_set)

    p_prev = sub.add_parser("preview", help="미리듣기 URL만 교체 (released 상태는 유지)")
    add_common(p_prev); add_url_args(p_prev)

    p_on = sub.add_parser("on", help="발매 모드 ON — URL을 함께 넣으면 한 번에 전환")
    add_common(p_on); add_url_args(p_on)
    p_on.add_argument("--force", action="store_true", help="스트리밍·미리듣기 URL이 모두 비어도 강제로 켬")

    p_off = sub.add_parser("off", help="발매 모드 OFF (발매 전 화면으로 복귀, URL은 유지)")
    add_common(p_off)

    return ap


def main(argv=None) -> int:
    ap = build_parser()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        ap.print_help()
        return 2
    args = ap.parse_args(argv)
    if not getattr(args, "cmd", None):
        ap.print_help()
        return 2
    path = Path(args.config).resolve() if args.config else default_config_path()
    cfg = load_config(path)

    if args.cmd == "status":
        errors, warns = validate_config(cfg)
        if args.json:
            print(json.dumps({"config": str(path), "errors": errors, "warnings": warns, "config_data": cfg}, ensure_ascii=False, indent=2))
        else:
            print_status(cfg, path)
            for w in warns:
                print("WARN: " + w)
            for e in errors:
                print("ERROR: " + e)
        return 0 if not errors else 1

    if args.cmd == "check":
        errors, warns = validate_config(cfg)
        if args.json:
            print(json.dumps({"ok": not errors, "errors": errors, "warnings": warns}, ensure_ascii=False, indent=2))
        else:
            for w in warns:
                print("WARN: " + w)
            for e in errors:
                print("ERROR: " + e)
            if errors:
                print("CHECK FAIL: %d error(s), %d warning(s)" % (len(errors), len(warns)))
            else:
                print("CHECK OK: %d warning(s), 0 error(s)" % len(warns))
        return 0 if not errors else 1

    # 변경 명령: set / preview / on / off
    before = json.loads(json.dumps(cfg))
    changes = []
    if args.cmd in ("set", "preview", "on"):
        changes += apply_platform_args(cfg, args)
    if args.cmd == "on":
        plats = cfg.get("platforms") or {}
        pv = cfg.get("preview") or {}
        active = [k for k in PLATFORM_ORDER if (plats.get(k) or {}).get("url", "").strip()]
        has_pv = bool((pv.get("audio_url") or "").strip() or (pv.get("embed_url") or "").strip())
        if not active and not has_pv and not args.force:
            die("on: 스트리밍 URL 또는 미리듣기 URL이 최소 1개 필요합니다.\n"
                "  예) python3 switch_release.py on --spotify https://open.spotify.com/track/... --audio-url https://.../preview.mp3\n"
                "  (URL 없이 강제로 켜려면 --force)")
        if cfg.get("released") is not True:
            changes.append("released: false → true")
            cfg["released"] = True
    elif args.cmd == "off":
        if cfg.get("released") is not False:
            changes.append("released: true → false")
            cfg["released"] = False
    # 검증(반영 결과)
    errors, warns = validate_config(cfg)
    if errors:
        die("검증 실패 — 변경하지 않았습니다:\n  - " + "\n  - ".join(errors))
    for w in warns:
        print("WARN: " + w, file=sys.stderr)

    if not changes:
        print("NO_CHANGE: 바뀐 값이 없습니다.")
        print_status(cfg, path)
        return 0

    cfg["updated_at"] = now_kst_iso()
    print("변경 사항:")
    for c in changes:
        print("  - " + c)
    changed = write_config(path, cfg, dry_run=args.dry_run, no_backup=args.no_backup, backup_dir=args.backup_dir)
    if changed:
        print_status(cfg, path)
    if args.dry_run:
        print("DRY-RUN 완료: 파일 변경 없음")
        return 0
    print("다음 단계(발행): git add wzd-music/release-config.json && git commit -m \"release: WZD Music 발매 스위치 ON\" && git push")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ConfigError as e:  # pragma: no cover
        print("ERROR: %s" % e, file=sys.stderr)
        raise SystemExit(2)

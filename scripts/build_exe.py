"""Windows용 pubfinder와 배포 zip을 만든다.

    python scripts/build_exe.py

- 저장소 안 `.venv-build` 가상환경에서 빌드한다(전역 Python은 건드리지 않는다). PyInstaller와 pypdf는 없을 때만
  PyPI에서 설치하고, 이 프로그램은 설치하지 않고 저장소의 `src`를 그대로 넣는다.
- 결과: `dist/pubfinder/`(pubfinder.exe와 `_internal` 폴더), `dist/pubfinder-windows.zip`(그 폴더에 처음 쓰는 법, 제3자 고지,
  licenses 폴더를 더한 것).
- exe 하나로 묶지 않는다. 하나로 묶으면 켤 때마다 임시 폴더에 푸느라 몇 초가 더 걸린다. 쓰지 않는 Tcl 자료(`UNUSED`)도 뺀다.
- 제3자 고지에는 함께 들어가는 구성 요소(Python과 그에 딸린 OpenSSL·libffi·bzip2·xz·expat·libmpdec·SQLite, Tcl/Tk, pypdf,
  PyInstaller 부트로더, Microsoft C 런타임, 글꼴 Pretendard)의 판과 라이선스를 적고, 원문은 licenses 폴더에 넣는다.
- 라이선스 원문은 `scripts/third_party/`에 둔다(글꼴은 글꼴 폴더). 빌드에 쓰는 Python의 판이 원문의 판과 다르면 빌드하지 않는다.
- exe를 더블클릭하면 pubfinder 창(tkinter)이 뜬다. 웹 브라우저나 서버는 쓰지 않는다. 설정과 결과는 %LOCALAPPDATA%\\pubfinder에 남는다.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pubfinder import __version__  # noqa: E402
from pubfinder.desktop import draw  # noqa: E402
from pubfinder.desktop.look import BLUE  # noqa: E402

VENV = ROOT / ".venv-build"
DIST, WORK = ROOT / "dist", ROOT / "build"
THIRD_PARTY = ROOT / "scripts" / "third_party"
FONTS = ROOT / "src" / "pubfinder" / "desktop" / "fonts"
FONT_VERSION = "1.3.9"  # https://github.com/orioncactus/pretendard/releases/tag/v1.3.9 의 Medium과 Bold. 파일은 고치지 않았다.
# 쓰지 않는 Tcl/Tk 자료: 시간대, 달력과 대화 상자의 번역, 로고. 파일이 600개가 넘어 켜는 시간이 늘어난다.
UNUSED = ("_tcl_data/tzdata", "_tcl_data/msgs", "_tk_data/msgs", "_tk_data/images")
# scripts/third_party/ 원문의 출처(https://raw.githubusercontent.com/ 뒤의 경로). 2026-11-26에 받았다.
# 모두 Python 3.11.9 Windows 빌드에 들어 있는 판이다. 빌드용 Python을 바꾸면 원문도 그 판으로 다시 받고 EXPECTED를 고친다.
LICENSE_SOURCES = {
    "python-3.11.9-LICENSE.txt": "python/cpython/v3.11.9/LICENSE",
    "python-3.11.9-docs-license.txt": "python/cpython/v3.11.9/Doc/license.rst",
    "tcl-8.6.12-license.txt": "python/cpython-source-deps/tcl-core-8.6.12.1/license.terms",
    "tk-8.6.12-license.txt": "python/cpython-source-deps/tk-8.6.12.1/license.terms",
    "openssl-3.0.13-LICENSE.txt": "openssl/openssl/openssl-3.0.13/LICENSE.txt",
    "libffi-3.4.4-LICENSE.txt": "libffi/libffi/v3.4.4/LICENSE",
    "bzip2-1.0.8-LICENSE.txt": "python/cpython-source-deps/bzip2-1.0.8/LICENSE",
    "xz-5.2.5-COPYING.txt": "python/cpython-source-deps/xz-5.2.5/COPYING",
}
EXPECTED = {"python": "3.11.9", "tcl": "8.6.12", "openssl": "3.0.13"}
# 빌드용 Python에서 exe에 들어가는 구성 요소의 판을 읽는다.
_PROBE = ("import json, platform, ssl, pyexpat, decimal, sqlite3, tkinter; print(json.dumps({"
          "'python': platform.python_version(), 'tcl': tkinter.Tcl().call('info', 'patchlevel'), "
          "'openssl': ssl.OPENSSL_VERSION.split()[1], 'expat': pyexpat.EXPAT_VERSION.removeprefix('expat_'), "
          "'mpdec': decimal.__libmpdec_version__, 'sqlite': sqlite3.sqlite_version}))")
GUIDE = """pubfinder 처음 쓰는 법

1. 이 폴더를 통째로 원하는 곳에 두세요.
   pubfinder.exe만 따로 옮기면 켜지지 않습니다. 바탕 화면에서 켜고 싶으면 pubfinder.exe의 바로 가기를 만드세요.

2. Aside(https://aside.com)를 설치하고 로그인한 뒤, Aside 설정에서 AI 모델 공급자를 연결하세요.
   기본 모델은 Claude Sonnet 5.6입니다. Claude 계정(구독)이나 Anthropic API를 연결하면 바로 쓸 수 있습니다.
   Aside 앱의 Settings > Developers에서 CLI도 설치하세요.
   PowerShell에서 aside login을 실행하고, Aside 앱 설정(Settings)의 Devices 화면에서 승인하세요.
   aside --version이 1.로 시작하면 aside update로 올리세요.

3. pubfinder.exe를 실행하세요.
   Windows의 PC 보호 화면이 나오면 '추가 정보'를 누르고 '실행'을 누르세요.

4. 얼마나 꼼꼼히 찾을지 고르고 '시작하기'를 누르세요.

5. 논문 제목, 학술대회, 저자를 적고 '조사 시작'을 누르세요.
   몇 분 걸리고, 끝나면 알려 줍니다. 그동안 Aside는 다른 일에 쓰지 마세요.


알아 두기

- 학술대회에서 발표한 논문만 찾습니다. 학술지 논문은 찾지 못합니다.
- 조사할 때마다 Aside에 연결한 AI 모델의 사용료가 듭니다. 지난 기록이 있으면 시작 전에 어림한 값을 보여 줍니다.
- 여러 편은 '여러 편 조사'에서 CSV 파일로 한 번에 조사할 수 있습니다. 창을 닫아도 남은 논문은 다음에 이어서 할 수 있습니다.
- 설정과 결과는 %LOCALAPPDATA%\\pubfinder 폴더에 저장됩니다. 0.4.0부터는 새 버전을 어느 폴더에 풀어도 그대로 이어집니다.
- 프로그램을 지울 때는 이 폴더를 지우세요. 설정과 지난 결과까지 지우려면 %LOCALAPPDATA%\\pubfinder 폴더도 지우세요.
- 0.3 버전을 쓰던 경우 예전 폴더를 먼저 지우지 마세요. 0.3의 설정과 결과는 그 폴더 안에 있습니다.
  예전 pubfinder를 닫고, 새 버전을 처음 켠 화면의 '전에 쓰던 기록 가져오기'에서 그 폴더를 골라 가져온 뒤에 지우세요.
  이 폴더를 예전 폴더에 덮어썼다면 지우지 마세요. 새 프로그램도 그 안에 있습니다.
  이미 '시작하기'를 눌렀으면 '설정'의 '전에 쓰던 기록'에서 지난 결과만 가져올 수 있습니다.

자세한 설명: https://github.com/warezproject/pubfinder-public
함께 든 소프트웨어의 라이선스: 제3자 고지.txt와 licenses 폴더
"""
# exe의 속성과 작업 관리자에 나오는 이름과 판(PyInstaller의 버전 파일).
VERSION_FILE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
  kids=[
    StringFileInfo([StringTable("041204B0", [
      StringStruct("FileDescription", "pubfinder"), StringStruct("FileVersion", "{version}"),
      StringStruct("ProductName", "pubfinder"), StringStruct("ProductVersion", "{version}")])]),
    VarFileInfo([VarStruct("Translation", [0x412, 1200])])])
"""


def run(*args: str) -> None:
    print(">", " ".join(args), flush=True)
    subprocess.run(list(args), check=True, cwd=ROOT)


def _dist_info(name: str) -> Path | None:
    found = sorted((VENV / "Lib" / "site-packages").glob(f"{name}-*.dist-info"))
    return found[-1] if found else None


def _version(dist_info: Path | None) -> str:
    """`pypdf-7.1.0.dist-info` → `7.1.0`."""
    return dist_info.name.removesuffix(".dist-info").split("-", 1)[1] if dist_info else ""


def _first_text(dist_info: Path | None, pattern: str) -> str:
    if not dist_info:
        return ""
    return next((path.read_text(encoding="utf-8") for path in sorted(dist_info.rglob(pattern)) if path.is_file()), "")


def bundled_versions(python: str) -> dict[str, str]:
    """빌드용 Python에 든 Python·Tcl/Tk·OpenSSL·expat·libmpdec의 판."""
    out = subprocess.run([python, "-I", "-c", _PROBE], check=True, capture_output=True, text=True, cwd=ROOT).stdout
    return json.loads(out)


def version_mismatches(found: dict[str, str]) -> list[str]:
    return [f"{key}: 빌드용 {found.get(key, '?')}, 라이선스 원문 {want}"
            for key, want in EXPECTED.items() if found.get(key) != want]


def license_files() -> dict[str, str]:
    """zip의 licenses 폴더에 넣을 원문. 이름 → 내용."""
    files = {name: (THIRD_PARTY / name).read_text(encoding="utf-8") for name in LICENSE_SOURCES}
    pypdf, pyinstaller = _dist_info("pypdf"), _dist_info("pyinstaller")
    files[f"pypdf-{_version(pypdf)}-LICENSE.txt"] = _first_text(pypdf, "LICENSE*")
    files[f"pyinstaller-{_version(pyinstaller)}-COPYING.txt"] = _first_text(pyinstaller, "COPYING*")
    files[f"pretendard-{FONT_VERSION}-LICENSE.txt"] = (FONTS / "LICENSE.txt").read_text(encoding="utf-8")
    return {name: text for name, text in files.items() if text}


def third_party_notices(found: dict[str, str], licenses: dict[str, str]) -> str:
    """함께 들어가는 제3자 소프트웨어의 판·라이선스와 licenses 폴더의 원문 파일 이름."""
    pypdf = next((name for name in licenses if name.startswith("pypdf-")), "")
    pyinstaller = next((name for name in licenses if name.startswith("pyinstaller-")), "")
    rows = [
        (f"Python {found['python']}", "PSF License Agreement", "python-3.11.9-LICENSE.txt"),
        (f"Python에 함께 든 소프트웨어(expat {found['expat']}, libmpdec {found['mpdec']}, zlib 등)",
         "항목마다 다름(MIT, BSD 등)", "python-3.11.9-docs-license.txt의 Licenses and Acknowledgements for "
         "Incorporated Software"),
        (f"OpenSSL {found['openssl']}", "Apache-2.0", "openssl-3.0.13-LICENSE.txt"),
        ("libffi 3.4.4", "MIT", "libffi-3.4.4-LICENSE.txt"),
        ("bzip2 1.0.8", "bzip2 License(BSD 계열)", "bzip2-1.0.8-LICENSE.txt"),
        ("xz(liblzma) 5.2.5", "퍼블릭 도메인", "xz-5.2.5-COPYING.txt"),
        # Aside 2.x 세션의 사용량을 계정 DB에서 읽으려고 sqlite3를 쓴다.
        (f"SQLite {found.get('sqlite', '')}".strip(), "퍼블릭 도메인(https://sqlite.org/copyright.html)", ""),
        (f"Tcl {found['tcl']}", "Tcl/Tk License(BSD 계열)", "tcl-8.6.12-license.txt"),
        (f"Tk {found['tcl']}", "Tcl/Tk License(BSD 계열)", "tk-8.6.12-license.txt"),
        (f"pypdf {pypdf.split('-')[1] if pypdf else ''}", "BSD-3-Clause", pypdf),
        (f"PyInstaller {pyinstaller.split('-')[1] if pyinstaller else ''} 부트로더",
         "GPL-2.0-or-later, 부트로더 예외 조항", pyinstaller),
        ("Microsoft Visual C++ 런타임(VCRUNTIME140.dll), Universal C Runtime(ucrtbase.dll, api-ms-win-*.dll)",
         "Microsoft 재배포 조건", ""),
        (f"글꼴 Pretendard {FONT_VERSION}(Medium, Bold)", "SIL Open Font License 1.1", f"pretendard-{FONT_VERSION}-LICENSE.txt"),
    ]
    lines = ["pubfinder에 함께 들어 있는 제3자 소프트웨어", "",
             "각 구성 요소는 아래 라이선스를 따른다. 원문은 같은 폴더의 licenses 폴더에 있다.", ""]
    for index, (name, license_name, file) in enumerate(rows, 1):
        lines.append(f"{index}. {name}")
        lines.append(f"   라이선스: {license_name}")
        if file:
            lines.append(f"   원문: licenses/{file}")
        lines.append("")
    lines += [
        "PyInstaller 부트로더: 예외 조항에 따라 PyInstaller로 만든 실행 파일은 GPL의 조건을 따르지 않아도 된다.",
        "Microsoft C 런타임: Microsoft가 재배포를 허용한 런타임 파일로, exe가 돌아가는 데 필요해 PyInstaller가 함께 넣었다.",
    ]
    return "\n".join(lines) + "\n"


def _zip_text(zout: zipfile.ZipFile, name: str, text: str) -> None:
    """메모장에서 바로 읽히도록 UTF-8 BOM과 CRLF로 넣는다."""
    zout.writestr(name, "﻿" + text.replace("\r\n", "\n").replace("\n", "\r\n"))


def write_zip(archive: Path, folder: Path, found: dict[str, str]) -> None:
    """`folder`(pubfinder.exe와 `_internal`)를 통째로 넣고 안내와 고지를 더한다."""
    licenses = license_files()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zout:
        for path in sorted(path for path in folder.rglob("*") if path.is_file()):
            zout.write(path, f"pubfinder/{path.relative_to(folder).as_posix()}")
        _zip_text(zout, "pubfinder/처음 쓰는 법.txt", GUIDE)
        _zip_text(zout, "pubfinder/제3자 고지.txt", third_party_notices(found, licenses))
        for name, text in licenses.items():
            _zip_text(zout, f"pubfinder/licenses/{name}", text)


def main() -> int:
    if sys.platform != "win32":
        print("Windows에서만 만든다")
        return 1
    if not VENV.exists():
        venv.create(VENV, with_pip=True)
    python = str(VENV / "Scripts" / "python.exe")
    found = bundled_versions(python)
    if mismatches := version_mismatches(found):
        print("빌드용 Python의 판이 scripts/third_party/의 라이선스 원문과 다르다. 원문을 그 판으로 바꾼 뒤 다시 만든다.")
        print("\n".join(mismatches))
        return 1
    missing = [spec for name, spec in (("pyinstaller", "pyinstaller>=6"), ("pypdf", "pypdf>=4")) if not _dist_info(name)]
    if missing:
        run(python, "-m", "pip", "install", "--quiet", *missing)
    WORK.mkdir(exist_ok=True)
    icon, version = WORK / "pubfinder.ico", WORK / "version.txt"
    icon.write_bytes(draw.ico((16, 20, 24, 32, 40, 48, 64, 256), BLUE))
    numbers = tuple([*map(int, __version__.split(".")), 0, 0, 0][:4])
    version.write_text(VERSION_FILE.format(numbers=numbers, version=__version__), encoding="utf-8")
    # --paths src: 가상환경에 이 프로그램을 설치하지 않고(예전 판이 깔려 있어도) 저장소의 지금 소스로 만든다.
    run(python, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed", "--name", "pubfinder",
        "--icon", str(icon), "--version-file", str(version), "--add-data", f"{FONTS};pubfinder/desktop/fonts",
        "--paths", str(ROOT / "src"), "--distpath", str(DIST), "--workpath", str(WORK),
        "--specpath", str(WORK), str(ROOT / "scripts" / "pubfinder_entry.py"))
    folder, archive = DIST / "pubfinder", DIST / "pubfinder-windows.zip"
    for name in UNUSED:
        shutil.rmtree(folder / "_internal" / name)
    write_zip(archive, folder, found)
    files = [path for path in folder.rglob("*") if path.is_file()]
    print(f"만들었다: {folder}(파일 {len(files)}개, {sum(path.stat().st_size for path in files) / 1e6:.0f}MB), "
          f"{archive}({archive.stat().st_size / 1e6:.0f}MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

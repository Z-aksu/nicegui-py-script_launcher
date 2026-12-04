"""在 macOS 上为源码运行和 PyInstaller 构建授权组件。"""

import subprocess
import sys
from pathlib import Path


def build_helpers() -> tuple[Path, Path]:
    if sys.platform != "darwin":
        raise RuntimeError("macOS 授权组件必须在 macOS 上构建。")
    source = Path(__file__).resolve().parent / "macos_helpers"
    output = source.parent.parent / "build" / "macos-helpers"
    output.mkdir(parents=True, exist_ok=True)
    askpass = output / "workbench-askpass"
    runner = output / "workbench-admin-run"
    compiler = ["/usr/bin/xcrun", "clang", "-O2", "-Wall", "-Wextra"]
    subprocess.run(
        [*compiler, "-fobjc-arc", "-framework", "Cocoa", str(source / "askpass.m"), "-o", str(askpass)],
        check=True,
    )
    subprocess.run([*compiler, str(source / "run_admin.c"), "-o", str(runner)], check=True)
    return askpass, runner


if __name__ == "__main__":
    for executable in build_helpers():
        print(executable)

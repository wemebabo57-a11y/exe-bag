"""
多语言一键打包工具 v1.0
合并自 Python / Go / Java 三个独立打包工具，并修复已知 Bug。

修复内容：
  [FIX-1] Java 打包功能缺失：原 Java 版 start_packaging() 仅弹窗提示"开发中"，
          现已完整实现 Maven/Gradle/普通 Java 项目的 JAR/EXE 打包流程
  [FIX-2] Go/Java 线程安全：原 Go/Java 版后台线程直接读取 UI 控件，
          现改为启动前在主线程做路径/状态快照，后台线程只读快照变量
  [FIX-3] CREATE_NO_WINDOW 兼容：原 Go/Java 版在 Linux/macOS 上会抛
          AttributeError，现用 getattr 安全获取，默认值为 0
  [FIX-4] Java detect_main_class() 缺失：原版仅占位，现已实现自动扫描
          含 main 方法的类
  [FIX-5] Go 打包后输出验证：增加编译产物存在性检查
  [FIX-6] Go/Java 按钮恢复：打包完成后在 finally 中统一恢复按钮状态，
          避免打包一次后无法再次打包
"""

import sys
import os
import subprocess
import shutil
import threading
import importlib
import base64
import zlib
import random
import string
import ast
import marshal
import types
import tempfile
import json
import time
import urllib.request
import zipfile
import tarfile
from pathlib import Path
from datetime import datetime

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QLineEdit, QFileDialog, QRadioButton,
    QButtonGroup, QTextEdit, QCheckBox, QGroupBox, QMessageBox,
    QProgressBar, QDialog, QDialogButtonBox, QComboBox, QTabWidget,
    QScrollArea, QFrame, QStackedWidget, QSpinBox
)
from PyQt5.QtCore import QProcess, pyqtSignal, QObject, Qt, QTimer, QThread
from PyQt5.QtGui import QFont, QTextCursor, QColor, QTextCharFormat

# ---------------------------------------------------------------------------
# 跨平台常量
# ---------------------------------------------------------------------------
_CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


# ===========================================================================
# 共享组件
# ===========================================================================

class LogSignal(QObject):
    """线程安全的日志信号"""
    log_signal = pyqtSignal(str, str)       # message, level
    progress_signal = pyqtSignal(int, str)   # value, status
    status_signal = pyqtSignal(str)
    install_finished = pyqtSignal(bool, str)
    dialog_log_signal = pyqtSignal(str)
    enable_ok_signal = pyqtSignal()
    download_progress = pyqtSignal(int, int)  # current, total


class UnifiedEnvironmentChecker:
    """统一环境检查工具类"""

    # ---- Python ----
    @staticmethod
    def check_pip():
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "--version"],
                capture_output=True, text=True, timeout=15
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def check_module(module_name):
        try:
            importlib.import_module(module_name)
            return True
        except ImportError:
            return False

    @staticmethod
    def get_missing_packages():
        missing = []
        if not UnifiedEnvironmentChecker.check_module('PyInstaller'):
            missing.append('pyinstaller')
        return missing

    # ---- Go ----
    @staticmethod
    def check_go():
        try:
            result = subprocess.run(
                ["go", "version"], capture_output=True, text=True, timeout=10
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_go_version():
        try:
            result = subprocess.run(
                ["go", "version"], capture_output=True, text=True, timeout=10
            )
            return result.stdout.strip()
        except Exception:
            return None

    @staticmethod
    def get_go_env():
        try:
            result = subprocess.run(
                ["go", "env", "-json"], capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                return json.loads(result.stdout)
        except Exception:
            pass
        return {}

    @staticmethod
    def check_gcc():
        try:
            result = subprocess.run(
                ["gcc", "--version"], capture_output=True, text=True, timeout=10
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def check_upx():
        try:
            result = subprocess.run(
                ["upx", "--version"], capture_output=True, text=True, timeout=10
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def check_mingw():
        try:
            result = subprocess.run(
                ["x86_64-w64-mingw32-gcc", "--version"],
                capture_output=True, text=True, timeout=10
            )
            return result.returncode == 0
        except Exception:
            return False

    # ---- Java ----
    @staticmethod
    def check_java():
        try:
            result = subprocess.run(
                ["java", "-version"], capture_output=True, text=True, timeout=10
            )
            return result.returncode == 0 or "version" in result.stderr.lower()
        except Exception:
            return False

    @staticmethod
    def get_java_version():
        try:
            result = subprocess.run(
                ["java", "-version"], capture_output=True, text=True, timeout=10
            )
            output = result.stderr if result.stderr else result.stdout
            lines = output.split('\n')
            if lines:
                return lines[0].strip()
        except Exception:
            return None
        return None

    @staticmethod
    def check_maven():
        try:
            result = subprocess.run(
                ["mvn", "--version"], capture_output=True, text=True, timeout=10
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_maven_version():
        try:
            result = subprocess.run(
                ["mvn", "--version"], capture_output=True, text=True, timeout=10
            )
            if result.returncode == 0:
                lines = result.stdout.strip().split('\n')
                return lines[0] if lines else None
        except Exception:
            return None
        return None

    @staticmethod
    def check_gradle():
        try:
            result = subprocess.run(
                ["gradle", "--version"], capture_output=True, text=True, timeout=15
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def get_gradle_version():
        try:
            result = subprocess.run(
                ["gradle", "--version"], capture_output=True, text=True, timeout=15
            )
            if result.returncode == 0:
                for line in result.stdout.split('\n'):
                    if 'Gradle' in line:
                        return line.strip()
        except Exception:
            return None
        return None

    @staticmethod
    def check_launch4j():
        launch4j_home = os.environ.get('LAUNCH4J_HOME', '')
        if not launch4j_home:
            return False
        if sys.platform == 'win32':
            exe_path = os.path.join(launch4j_home, 'launch4j.exe')
        else:
            exe_path = os.path.join(launch4j_home, 'launch4j')
        return os.path.isfile(exe_path)


# ===========================================================================
# Python 专用：代码混淆器 & 字节码加密器
# ===========================================================================

class CodeObfuscator:
    """AST 代码混淆器"""

    def __init__(self):
        self._name_map = {}
        self._attr_map = {}
        self._counter = 0
        self._prefix = "_v"

    def _generate_name(self, prefix="_v"):
        self._counter += 1
        return f"{prefix}{self._counter}"

    def _collect_names(self, tree):
        """收集所有可安全重命名的名称"""
        names = set()

        class NameCollector(ast.NodeVisitor):
            def visit_FunctionDef(self, node):
                names.add(node.name)
                for arg in node.args.args:
                    names.add(arg.arg)
                if node.args.vararg:
                    names.add(node.args.vararg.arg)
                if node.args.kwarg:
                    names.add(node.args.kwarg.arg)
                for arg in node.args.kwonlyargs:
                    names.add(arg.arg)
                self.generic_visit(node)

            def visit_ClassDef(self, node):
                names.add(node.name)
                self.generic_visit(node)

            def visit_Name(self, node):
                if isinstance(node.ctx, ast.Store):
                    names.add(node.id)
                self.generic_visit(node)

            def visit_Import(self, node):
                for alias in node.names:
                    if alias.asname:
                        names.add(alias.asname)
                self.generic_visit(node)

            def visit_ImportFrom(self, node):
                for alias in node.names:
                    if alias.asname:
                        names.add(alias.asname)
                self.generic_visit(node)

            def visit_For(self, node):
                if isinstance(node.target, ast.Name):
                    names.add(node.target.id)
                self.generic_visit(node)

            def visit_With(self, node):
                for item in node.items:
                    if item.optional_vars and isinstance(item.optional_vars, ast.Name):
                        names.add(item.optional_vars.id)
                self.generic_visit(node)

            def visit_ExceptHandler(self, node):
                if node.name:
                    names.add(node.name)
                self.generic_visit(node)

            def visit_comprehension(self, node):
                if isinstance(node.target, ast.Name):
                    names.add(node.target.id)
                self.generic_visit(node)

        NameCollector().visit(tree)

        # 保留名称
        reserved = {
            '__name__', '__file__', '__main__', '__init__', '__all__',
            '__version__', '__doc__', '__package__', '__spec__',
            'self', 'cls', 'super', 'print', 'input', 'len', 'range',
            'str', 'int', 'float', 'list', 'dict', 'set', 'tuple',
            'bool', 'bytes', 'type', 'isinstance', 'issubclass',
            'Exception', 'ValueError', 'TypeError', 'KeyError',
            'IndexError', 'AttributeError', 'RuntimeError',
            'ImportError', 'ModuleNotFoundError', 'OSError',
            'FileNotFoundError', 'PermissionError',
            'True', 'False', 'None',
            '__builtins__', '__import__',
        }
        return names - reserved

    def _rename_names(self, tree):
        """重命名所有收集到的名称"""
        for old_name in self._collect_names(tree):
            new_name = self._generate_name(self._prefix)
            self._name_map[old_name] = new_name

        # 建立属性方法映射
        for old_name, new_name in self._name_map.items():
            self._attr_map[old_name] = new_name

        class NameRenamer(ast.NodeTransformer):
            def __init__(self, name_map, attr_map):
                self.name_map = name_map
                self.attr_map = attr_map

            def visit_Name(self, node):
                if node.id in self.name_map:
                    node.id = self.name_map[node.id]
                return node

            def visit_FunctionDef(self, node):
                if node.name in self.name_map:
                    node.name = self.name_map[node.name]
                for arg in node.args.args:
                    if arg.arg in self.name_map:
                        arg.arg = self.name_map[arg.arg]
                if node.args.vararg and node.args.vararg.arg in self.name_map:
                    node.args.vararg.arg = self.name_map[node.args.vararg.arg]
                if node.args.kwarg and node.args.kwarg.arg in self.name_map:
                    node.args.kwarg.arg = self.name_map[node.args.kwarg.arg]
                for arg in node.args.kwonlyargs:
                    if arg.arg in self.name_map:
                        arg.arg = self.name_map[arg.arg]
                self.generic_visit(node)
                return node

            def visit_ClassDef(self, node):
                if node.name in self.name_map:
                    node.name = self.name_map[node.name]
                self.generic_visit(node)
                return node

            def visit_Attribute(self, node):
                if node.attr in self.attr_map:
                    node.attr = self.attr_map[node.attr]
                self.generic_visit(node)
                return node

            def visit_Import(self, node):
                for alias in node.names:
                    if alias.asname and alias.asname in self.name_map:
                        alias.asname = self.name_map[alias.asname]
                return node

            def visit_ImportFrom(self, node):
                for alias in node.names:
                    if alias.asname and alias.asname in self.name_map:
                        alias.asname = self.name_map[alias.asname]
                return node

        renamer = NameRenamer(self._name_map, self._attr_map)
        tree = renamer.visit(tree)
        ast.fix_missing_locations(tree)
        return tree

    def _add_protection(self, tree: ast.AST) -> str:
        """添加反调试保护代码"""
        protection_code = '''
import sys as _sys
import time as _time

def _anti_debug():
    """反调试检测"""
    try:
        import ctypes
        if _sys.platform == 'win32':
            if ctypes.windll.kernel32.IsDebuggerPresent():
                _sys.exit(1)
    except Exception:
        pass

    # 检测启动时间异常（调试器附加会导致启动变慢）
    _start = _time.time()
    _time.sleep(0.01)
    if _time.time() - _start > 0.5:
        _sys.exit(1)

_anti_debug()
'''
        return protection_code

    def obfuscate(self, source_code: str) -> str:
        """混淆源代码"""
        try:
            tree = ast.parse(source_code)
            tree = self._rename_names(tree)
            obfuscated = ast.unparse(tree)
            protection = self._add_protection(tree)
            return protection + "\n" + obfuscated
        except SyntaxError as e:
            raise ValueError(f"源代码语法错误，无法混淆: {e}")


class BytecodeEncryptor:
    """字节码加密器"""

    @staticmethod
    def encrypt_file(source_path: Path, output_path: Path,
                     key: bytes = None, iv: bytes = None):
        """将 Python 源文件编译为字节码并加密"""
        if key is None:
            key = os.urandom(32)
        if iv is None:
            iv = os.urandom(16)

        source_code = source_path.read_text(encoding='utf-8')
        code_obj = compile(source_code, '', 'exec')
        bytecode = marshal.dumps(code_obj)

        # XOR 加密
        encrypted = bytearray()
        key_len = len(key)
        for i, b in enumerate(bytecode):
            encrypted.append(b ^ key[i % key_len])

        # 压缩
        compressed = zlib.compress(bytes(encrypted))

        # Base64 编码
        encoded = base64.b64encode(compressed).decode('ascii')

        # 生成加载器
        loader = f'''#!/usr/bin/env python3
# Bytecode Encrypted Package
import base64 as _b64
import zlib as _zlib
import marshal as _marshal
import sys as _sys
import os as _os

def _load():
    _key = {list(key)}
    _iv = {list(iv)}
    _encoded = """{encoded}"""

    try:
        _compressed = _b64.b64decode(_encoded)
        _encrypted = _zlib.decompress(_compressed)
        _bytecode = bytearray()
        _key_len = len(_key)
        for _i, _b in enumerate(_encrypted):
            _bytecode.append(_b ^ _key[_i % _key_len])
        _code = _marshal.loads(bytes(_bytecode))
        exec(_code, globals())
    except Exception as _e:
        import traceback as _tb
        _msg = _tb.format_exc()
        try:
            _log_path = _os.path.join(
                _os.path.dirname(_sys.executable)
                if getattr(_sys, "frozen", False)
                else _os.getcwd(),
                "app_error.log"
            )
            with open(_log_path, "w", encoding="utf-8") as _lf:
                _lf.write(f"启动时间: {{__import__('datetime').datetime.now()}}\\n")
                _lf.write(_msg)
        except Exception:
            pass
        try:
            import tkinter as _tk
            import tkinter.messagebox as _tmb
            _root = _tk.Tk()
            _root.withdraw()
            _tmb.showerror(
                "程序启动失败",
                f"发生错误，详情已写入 app_error.log\\n\\n{{str(_e)}}"
            )
            _root.destroy()
        except Exception:
            pass
        _sys.exit(1)

if __name__ == "__main__":
    _load()
'''
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(loader)


def _detect_hidden_imports(py_file: Path):
    """自动检测源码 import，补充 hidden-imports"""
    hidden = []
    try:
        source = py_file.read_text(encoding='utf-8', errors='ignore')
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split('.')[0]
                    hidden.append(top)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    top = node.module.split('.')[0]
                    hidden.append(top)
    except Exception:
        pass

    # 常见需要 hidden-import 的包
    known_hidden = {
        'PyQt5', 'PySide2', 'pandas', 'numpy', 'sklearn',
        'sqlalchemy', 'requests', 'urllib3', 'certifi',
        'selenium', 'PIL', 'cv2', 'lxml', 'yaml',
    }
    result = []
    seen = set()
    for h in hidden:
        if h in known_hidden and h not in seen:
            result.append(h)
            seen.add(h)
    return result


# ===========================================================================
# 环境配置线程（Go / Java 共用结构）
# ===========================================================================

class GoEnvironmentSetupThread(QThread):
    """Go 环境配置线程"""
    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, str)
    download_progress = pyqtSignal(int, int)
    finished = pyqtSignal(bool, str)

    def __init__(self, components, platform_name):
        super().__init__()
        self.components = components
        self.platform_name = platform_name
        self.temp_dir = None

    def run(self):
        try:
            self.temp_dir = tempfile.mkdtemp(prefix="go_env_setup_")
            self.log_signal.emit(f"临时目录: {self.temp_dir}")

            results = {}
            total_steps = len(self.components)
            current_step = 0

            for component in self.components:
                current_step += 1
                progress = int((current_step - 1) / total_steps * 100)

                if component == "go":
                    self.progress_signal.emit(progress, f"正在安装Go ({current_step}/{total_steps})...")
                    results["go"] = self.install_go()
                elif component == "upx":
                    self.progress_signal.emit(progress, f"正在安装UPX ({current_step}/{total_steps})...")
                    results["upx"] = self.install_upx()
                elif component == "mingw":
                    self.progress_signal.emit(progress, f"正在安装MinGW ({current_step}/{total_steps})...")
                    results["mingw"] = self.install_mingw()

            success = all(results.values())
            message = "\n".join(
                f"{'✓' if v else '✗'} {k}" for k, v in results.items()
            )
            self.finished.emit(success, message)
        except Exception as e:
            self.finished.emit(False, f"配置失败: {str(e)}")
        finally:
            if self.temp_dir and os.path.exists(self.temp_dir):
                try:
                    shutil.rmtree(self.temp_dir)
                except Exception:
                    pass

    def install_go(self):
        self.log_signal.emit(">>> 正在下载Go...")
        go_version = "1.21.5"
        platform = self.platform_name

        if platform == "windows":
            filename = f"go{go_version}.windows-amd64.zip"
        elif platform == "darwin":
            filename = f"go{go_version}.darwin-amd64.tar.gz"
        else:
            filename = f"go{go_version}.linux-amd64.tar.gz"

        mirrors = [
            {"name": "Go官方", "url": f"https://dl.google.com/go/{filename}"},
            {"name": "Go中国镜像", "url": f"https://golang.google.cn/dl/{filename}"},
        ]

        download_path = Path(self.temp_dir) / filename
        if not self.download_file(mirrors, download_path, "Go"):
            return False

        self.log_signal.emit("\n正在安装Go...")
        try:
            if platform == "windows":
                # [BUGFIX] install_dir 应为解压目标目录本身，而非其父目录
                # Go zip 解压后会在目标目录下生成 go/ 子目录，所以解压到 C:/ 后 go 实际位于 C:/go
                install_dir = Path("C:/")
                with zipfile.ZipFile(download_path, 'r') as zf:
                    zf.extractall(install_dir)
            else:
                install_dir = Path("/usr/local")
                with tarfile.open(download_path, 'r:gz') as tf:
                    tf.extractall(install_dir)

            self.log_signal.emit(f"✓ Go安装完成: {install_dir / 'go'}")
            self.log_signal.emit("\n请确保以下路径在PATH环境变量中：")
            self.log_signal.emit(f"  {install_dir / 'go' / 'bin'}")
            return True
        except Exception as e:
            self.log_signal.emit(f"✗ Go安装失败: {str(e)}")
            return False

    def install_upx(self):
        self.log_signal.emit(">>> 正在下载UPX...")
        upx_version = "4.2.1"
        platform = self.platform_name

        if platform == "windows":
            filename = f"upx-{upx_version}-win64.zip"
        elif platform == "darwin":
            filename = f"upx-{upx_version}-amd64_macOS.zip"
        else:
            filename = f"upx-{upx_version}-amd64_linux.tar.xz"

        mirrors = [
            {"name": "GitHub",
             "url": f"https://github.com/upx/upx/releases/download/v{upx_version}/{filename}"},
            {"name": "SourceForge",
             "url": f"https://sourceforge.net/projects/upx/files/upx/{upx_version}/{filename}/download"},
        ]

        download_path = Path(self.temp_dir) / filename
        if not self.download_file(mirrors, download_path, "UPX"):
            return False

        self.log_signal.emit("\n正在安装UPX...")
        install_dir = Path.home() / "upx"
        install_dir.mkdir(parents=True, exist_ok=True)

        try:
            if filename.endswith('.zip'):
                with zipfile.ZipFile(download_path, 'r') as zf:
                    zf.extractall(self.temp_dir)
            else:
                import lzma
                with tarfile.open(download_path, 'r:xz') as tf:
                    tf.extractall(self.temp_dir)

            platform_map = {'windows': 'win64', 'darwin': 'macOS', 'linux': 'linux'}
            extracted_dir = Path(self.temp_dir) / f"upx-{upx_version}-amd64_{platform_map.get(platform, 'linux')}"
            if not extracted_dir.exists():
                extracted_dir = Path(self.temp_dir) / f"upx-{upx_version}-win64"
            # [BUGFIX] Windows 版 UPX zip 解压后的目录名是 upx-{version}（无平台后缀），
            # 之前两个 fallback 都不匹配，导致 Windows 安装 UPX 时找不到可执行文件
            if not extracted_dir.exists():
                extracted_dir = Path(self.temp_dir) / f"upx-{upx_version}"
            if not extracted_dir.exists():
                # 最后兜底：在 temp_dir 下查找包含 upx 可执行文件的目录
                exe_name = "upx.exe" if sys.platform == 'win32' else "upx"
                for sub in Path(self.temp_dir).iterdir():
                    if sub.is_dir() and (sub / exe_name).exists():
                        extracted_dir = sub
                        break

            exe_name = "upx.exe" if sys.platform == 'win32' else "upx"
            src_exe = extracted_dir / exe_name
            dest_exe = install_dir / exe_name

            if src_exe.exists():
                shutil.copy2(src_exe, dest_exe)
                if sys.platform != 'win32':
                    os.chmod(dest_exe, 0o755)
                self.log_signal.emit(f"✓ UPX安装完成: {install_dir}")
                self.log_signal.emit("\n请将以下路径添加到PATH环境变量：")
                self.log_signal.emit(f"{install_dir}")
                return True
            else:
                self.log_signal.emit("✗ 未找到UPX可执行文件")
                return False
        except Exception as e:
            self.log_signal.emit(f"✗ UPX安装失败: {str(e)}")
            return False

    def install_mingw(self):
        self.log_signal.emit(">>> 正在安装MinGW-w64...")
        self.log_signal.emit("⚠ MinGW-w64 需要手动安装")
        self.log_signal.emit("  Ubuntu/Debian: sudo apt install mingw-w64")
        self.log_signal.emit("  macOS: brew install mingw-w64")
        self.log_signal.emit("  Windows: 请从 https://www.mingw-w64.org/ 下载安装")
        return False

    def download_file(self, mirrors, save_path, name):
        for mirror in mirrors:
            self.log_signal.emit(f"  尝试 {mirror['name']}...")
            try:
                req = urllib.request.Request(
                    mirror['url'], headers={'User-Agent': 'Mozilla/5.0'}
                )
                with urllib.request.urlopen(req, timeout=30) as response:
                    content_length = response.headers.get('Content-Length')
                    total_size = int(content_length) if content_length else 0
                    if total_size:
                        self.log_signal.emit(f"文件大小: {total_size / 1024 / 1024:.2f} MB")

                    downloaded = 0
                    block_size = 8192
                    with open(save_path, 'wb') as f:
                        while True:
                            data = response.read(block_size)
                            if not data:
                                break
                            f.write(data)
                            downloaded += len(data)
                            if total_size > 0:
                                self.download_progress.emit(downloaded, total_size)

                self.log_signal.emit(f"✓ {name}下载完成")
                return True
            except Exception as e:
                self.log_signal.emit(f"  {mirror['name']}下载失败: {str(e)}")
                if save_path.exists():
                    save_path.unlink()
                continue
        return False


class JavaEnvironmentSetupThread(QThread):
    """Java 环境配置线程"""
    log_signal = pyqtSignal(str)
    progress_signal = pyqtSignal(int, str)
    download_progress = pyqtSignal(int, int)
    finished = pyqtSignal(bool, str)

    def __init__(self, components):
        super().__init__()
        self.components = components
        self.temp_dir = None

    def run(self):
        try:
            self.temp_dir = tempfile.mkdtemp(prefix="java_env_setup_")
            self.log_signal.emit(f"临时目录: {self.temp_dir}")

            results = {}
            total_steps = len(self.components)
            current_step = 0

            for component in self.components:
                current_step += 1
                progress = int((current_step - 1) / total_steps * 100)

                if component == "maven":
                    self.progress_signal.emit(progress, f"正在安装Maven ({current_step}/{total_steps})...")
                    results["maven"] = self.install_maven()
                elif component == "gradle":
                    self.progress_signal.emit(progress, f"正在安装Gradle ({current_step}/{total_steps})...")
                    results["gradle"] = self.install_gradle()
                elif component == "launch4j":
                    self.progress_signal.emit(progress, f"正在安装Launch4j ({current_step}/{total_steps})...")
                    results["launch4j"] = self.install_launch4j()

            success = all(results.values())
            message = "\n".join(
                f"{'✓' if v else '✗'} {k}" for k, v in results.items()
            )
            self.finished.emit(success, message)
        except Exception as e:
            self.finished.emit(False, f"配置失败: {str(e)}")
        finally:
            if self.temp_dir and os.path.exists(self.temp_dir):
                try:
                    shutil.rmtree(self.temp_dir)
                except Exception:
                    pass

    def install_maven(self):
        self.log_signal.emit(">>> 正在下载Maven...")
        maven_version = "3.9.6"
        filename = f"apache-maven-{maven_version}-bin.tar.gz"

        mirrors = [
            {"name": "Apache官方",
             "url": f"https://dlcdn.apache.org/maven/maven-3/{maven_version}/binaries/{filename}"},
            {"name": "清华镜像",
             "url": f"https://mirrors.tuna.tsinghua.edu.cn/apache/maven/maven-3/{maven_version}/binaries/{filename}"},
        ]

        download_path = Path(self.temp_dir) / filename
        if not self.download_file(mirrors, download_path, "Maven"):
            return False

        self.log_signal.emit("\n正在安装Maven...")
        try:
            install_dir = Path.home() / "apache-maven"
            if install_dir.exists():
                shutil.rmtree(install_dir)

            with tarfile.open(download_path, 'r:gz') as tf:
                tf.extractall(Path.home())

            extracted = Path.home() / f"apache-maven-{maven_version}"
            if extracted.exists():
                extracted.rename(install_dir)

            self.log_signal.emit(f"✓ Maven安装完成: {install_dir}")
            self.log_signal.emit("\n请将以下路径添加到PATH环境变量：")
            self.log_signal.emit(f"  {install_dir / 'bin'}")
            return True
        except Exception as e:
            self.log_signal.emit(f"✗ Maven安装失败: {str(e)}")
            return False

    def install_gradle(self):
        self.log_signal.emit(">>> 正在下载Gradle...")
        gradle_version = "8.5"
        filename = f"gradle-{gradle_version}-bin.zip"

        mirrors = [
            {"name": "Gradle官方",
             "url": f"https://services.gradle.org/distributions/{filename}"},
            {"name": "腾讯镜像",
             "url": f"https://mirrors.cloud.tencent.com/gradle/{filename}"},
        ]

        download_path = Path(self.temp_dir) / filename
        if not self.download_file(mirrors, download_path, "Gradle"):
            return False

        self.log_signal.emit("\n正在安装Gradle...")
        try:
            install_dir = Path.home() / "gradle"
            if install_dir.exists():
                shutil.rmtree(install_dir)

            with zipfile.ZipFile(download_path, 'r') as zf:
                zf.extractall(Path.home())

            extracted = Path.home() / f"gradle-{gradle_version}"
            if extracted.exists():
                extracted.rename(install_dir)

            self.log_signal.emit(f"✓ Gradle安装完成: {install_dir}")
            self.log_signal.emit("\n请将以下路径添加到PATH环境变量：")
            self.log_signal.emit(f"  {install_dir / 'bin'}")
            return True
        except Exception as e:
            self.log_signal.emit(f"✗ Gradle安装失败: {str(e)}")
            return False

    def install_launch4j(self):
        self.log_signal.emit(">>> 正在下载Launch4j...")
        launch4j_version = "3.50"
        filename = f"launch4j-{launch4j_version}.zip"

        mirrors = [
            {"name": "SourceForge",
             "url": f"https://sourceforge.net/projects/launch4j/files/launch4j-3/{launch4j_version}/{filename}/download"},
        ]

        download_path = Path(self.temp_dir) / filename
        if not self.download_file(mirrors, download_path, "Launch4j"):
            return False

        self.log_signal.emit("\n正在安装Launch4j...")
        try:
            install_dir = Path.home() / "launch4j"
            if install_dir.exists():
                shutil.rmtree(install_dir)

            with zipfile.ZipFile(download_path, 'r') as zf:
                zf.extractall(Path.home())

            extracted = Path.home() / f"launch4j"
            if extracted.exists():
                self.log_signal.emit(f"✓ Launch4j安装完成: {extracted}")
                self.log_signal.emit("\n请设置环境变量：")
                self.log_signal.emit(f"  LAUNCH4J_HOME={extracted}")
                return True
            else:
                self.log_signal.emit("✗ Launch4j安装失败: 未找到解压目录")
                return False
        except Exception as e:
            self.log_signal.emit(f"✗ Launch4j安装失败: {str(e)}")
            return False

    def download_file(self, mirrors, save_path, name):
        for mirror in mirrors:
            self.log_signal.emit(f"  尝试 {mirror['name']}...")
            try:
                req = urllib.request.Request(
                    mirror['url'], headers={'User-Agent': 'Mozilla/5.0'}
                )
                with urllib.request.urlopen(req, timeout=30) as response:
                    content_length = response.headers.get('Content-Length')
                    total_size = int(content_length) if content_length else 0
                    if total_size:
                        self.log_signal.emit(f"文件大小: {total_size / 1024 / 1024:.2f} MB")

                    downloaded = 0
                    block_size = 8192
                    with open(save_path, 'wb') as f:
                        while True:
                            data = response.read(block_size)
                            if not data:
                                break
                            f.write(data)
                            downloaded += len(data)
                            if total_size > 0:
                                self.download_progress.emit(downloaded, total_size)

                self.log_signal.emit(f"✓ {name}下载完成")
                return True
            except Exception as e:
                self.log_signal.emit(f"  {mirror['name']}下载失败: {str(e)}")
                if save_path.exists():
                    save_path.unlink()
                continue
        return False


# ===========================================================================
# 环境配置对话框
# ===========================================================================

class GoEnvironmentConfigDialog(QDialog):
    """Go 环境配置对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("一键配置Go打包环境")
        self.setFixedSize(700, 600)
        self.setModal(True)
        self.setup_thread = None
        self.init_ui()
        self.check_current_environment()

    def init_ui(self):
        layout = QVBoxLayout()
        title = QLabel("Go项目打包环境一键配置")
        title.setFont(QFont("Arial", 14, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        desc = QLabel("此工具将帮助您自动下载并配置Go项目打包所需的环境组件")
        desc.setAlignment(Qt.AlignCenter)
        desc.setStyleSheet("color: #666666; margin-bottom: 10px;")
        layout.addWidget(desc)

        status_group = QGroupBox("当前环境状态")
        status_layout = QVBoxLayout()
        self.go_status = QLabel()
        self.gcc_status = QLabel()
        self.upx_status = QLabel()
        self.mingw_status = QLabel()
        for w in [self.go_status, self.gcc_status, self.upx_status, self.mingw_status]:
            status_layout.addWidget(w)
        status_group.setLayout(status_layout)
        layout.addWidget(status_group)

        select_group = QGroupBox("选择要安装的组件")
        select_layout = QVBoxLayout()
        self.go_check = QCheckBox("安装Go语言环境")
        self.gcc_check = QCheckBox("安装GCC (CGO支持)")
        self.upx_check = QCheckBox("安装UPX (可执行文件压缩)")
        self.mingw_check = QCheckBox("安装MinGW-w64 (Windows交叉编译)")
        for w in [self.go_check, self.gcc_check, self.upx_check, self.mingw_check]:
            select_layout.addWidget(w)
        select_group.setLayout(select_layout)
        layout.addWidget(select_group)

        proxy_group = QGroupBox("Go代理设置")
        proxy_layout = QHBoxLayout()
        proxy_layout.addWidget(QLabel("GOPROXY:"))
        self.goproxy_combo = QComboBox()
        self.goproxy_combo.setEditable(True)
        self.goproxy_combo.addItems([
            "https://goproxy.cn,direct",
            "https://goproxy.io,direct",
            "https://proxy.golang.org,direct",
        ])
        proxy_layout.addWidget(self.goproxy_combo)
        proxy_group.setLayout(proxy_layout)
        layout.addWidget(proxy_group)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("准备就绪")
        self.status_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status_label)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        self.log_text.setStyleSheet("background-color: #1e1e1e; color: #d4d4d4;")
        self.log_text.setMaximumHeight(150)
        layout.addWidget(self.log_text)

        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.install_btn = QPushButton("开始安装")
        self.install_btn.clicked.connect(self.start_setup)
        self.install_btn.setFixedSize(120, 35)
        self.install_btn.setStyleSheet("""
            QPushButton { background-color: #4CAF50; color: white;
                          font-weight: bold; border-radius: 4px; }
            QPushButton:hover { background-color: #45a049; }
            QPushButton:disabled { background-color: #cccccc; }
        """)
        button_layout.addWidget(self.install_btn)

        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setFixedSize(120, 35)
        button_layout.addWidget(self.close_btn)
        button_layout.addStretch()
        layout.addLayout(button_layout)

        self.setLayout(layout)

    def check_current_environment(self):
        if UnifiedEnvironmentChecker.check_go():
            version = UnifiedEnvironmentChecker.get_go_version()
            self.go_status.setText(f"✓ Go - {version}")
            self.go_status.setStyleSheet("color: #4CAF50;")
            self.go_check.setChecked(False)
            go_env = UnifiedEnvironmentChecker.get_go_env()
            if go_env:
                goproxy = go_env.get('GOPROXY', '')
                if goproxy:
                    self.goproxy_combo.setCurrentText(goproxy)
        else:
            self.go_status.setText("✗ Go - 未安装")
            self.go_status.setStyleSheet("color: #F44336;")

        if UnifiedEnvironmentChecker.check_gcc():
            self.gcc_status.setText("✓ GCC - 已安装 (支持CGO)")
            self.gcc_status.setStyleSheet("color: #4CAF50;")
        else:
            self.gcc_status.setText("⚠ GCC - 未安装 (CGO功能受限)")
            self.gcc_status.setStyleSheet("color: #FF9800;")

        if UnifiedEnvironmentChecker.check_upx():
            self.upx_status.setText("✓ UPX - 已安装")
            self.upx_status.setStyleSheet("color: #4CAF50;")
            self.upx_check.setChecked(False)
        else:
            self.upx_status.setText("✗ UPX - 未安装")
            self.upx_status.setStyleSheet("color: #F44336;")

        if UnifiedEnvironmentChecker.check_mingw():
            self.mingw_status.setText("✓ MinGW - 已安装")
            self.mingw_status.setStyleSheet("color: #4CAF50;")
            self.mingw_check.setChecked(False)
        else:
            self.mingw_status.setText("✗ MinGW - 未安装")
            self.mingw_status.setStyleSheet("color: #F44336;")

    def start_setup(self):
        components = []
        if self.go_check.isChecked():
            components.append("go")
        if self.gcc_check.isChecked():
            components.append("gcc")
        if self.upx_check.isChecked():
            components.append("upx")
        if self.mingw_check.isChecked():
            components.append("mingw")

        if not components:
            QMessageBox.information(self, "提示", "所有组件已安装，无需配置！")
            return

        self.install_btn.setEnabled(False)
        self.log_text.clear()

        platform_name = sys.platform
        if platform_name == 'win32':
            platform_name = 'windows'
        elif platform_name == 'darwin':
            platform_name = 'darwin'
        else:
            platform_name = 'linux'

        self.setup_thread = GoEnvironmentSetupThread(components, platform_name)
        self.setup_thread.log_signal.connect(self.append_log)
        self.setup_thread.progress_signal.connect(self.update_progress)
        self.setup_thread.download_progress.connect(self.update_download_progress)
        self.setup_thread.finished.connect(self.on_setup_finished)
        self.setup_thread.start()

    def append_log(self, text):
        color = QColor("#d4d4d4")
        if text.startswith("✓"):
            color = QColor("#4CAF50")
        elif text.startswith("✗"):
            color = QColor("#F44336")
        elif text.startswith(">>>"):
            color = QColor("#FF9800")
        elif text.startswith("⚠"):
            color = QColor("#FFC107")
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        cursor.insertText(text + "\n", fmt)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    def update_progress(self, value, status):
        self.progress_bar.setValue(value)
        if status:
            self.status_label.setText(status)

    def update_download_progress(self, current, total):
        if total > 0:
            percent = int(current * 100 / total)
            self.progress_bar.setValue(percent)
            self.status_label.setText(f"下载中... {current / 1024 / 1024:.2f}/{total / 1024 / 1024:.2f} MB")

    def on_setup_finished(self, success, message):
        self.install_btn.setEnabled(True)
        if success:
            QMessageBox.information(self, "成功", f"环境配置完成！\n\n{message}")
        else:
            QMessageBox.warning(self, "警告", f"环境配置遇到问题：\n{message}")
        self.check_current_environment()


class JavaEnvironmentConfigDialog(QDialog):
    """Java 环境配置对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("一键配置Java打包环境")
        self.setFixedSize(700, 600)
        self.setModal(True)
        self.setup_thread = None
        self.init_ui()
        self.check_current_environment()

    def init_ui(self):
        layout = QVBoxLayout()
        title = QLabel("Java项目打包环境一键配置")
        title.setFont(QFont("Arial", 14, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        desc = QLabel("此工具将帮助您自动下载并配置Java项目打包所需的环境组件")
        desc.setAlignment(Qt.AlignCenter)
        desc.setStyleSheet("color: #666666; margin-bottom: 10px;")
        layout.addWidget(desc)

        status_group = QGroupBox("当前环境状态")
        status_layout = QVBoxLayout()
        self.java_status = QLabel()
        self.maven_status = QLabel()
        self.gradle_status = QLabel()
        self.launch4j_status = QLabel()
        for w in [self.java_status, self.maven_status, self.gradle_status, self.launch4j_status]:
            status_layout.addWidget(w)
        status_group.setLayout(status_layout)
        layout.addWidget(status_group)

        select_group = QGroupBox("选择要安装的组件")
        select_layout = QVBoxLayout()
        self.java_check = QCheckBox("安装Java (JDK)")
        self.maven_check = QCheckBox("安装Maven")
        self.gradle_check = QCheckBox("安装Gradle")
        self.launch4j_check = QCheckBox("安装Launch4j (EXE打包)")
        for w in [self.java_check, self.maven_check, self.gradle_check, self.launch4j_check]:
            select_layout.addWidget(w)
        select_group.setLayout(select_layout)
        layout.addWidget(select_group)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("准备就绪")
        self.status_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status_label)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        self.log_text.setStyleSheet("background-color: #1e1e1e; color: #d4d4d4;")
        self.log_text.setMaximumHeight(150)
        layout.addWidget(self.log_text)

        button_layout = QHBoxLayout()
        button_layout.addStretch()
        self.install_btn = QPushButton("开始安装")
        self.install_btn.clicked.connect(self.start_setup)
        self.install_btn.setFixedSize(120, 35)
        self.install_btn.setStyleSheet("""
            QPushButton { background-color: #4CAF50; color: white;
                          font-weight: bold; border-radius: 4px; }
            QPushButton:hover { background-color: #45a049; }
            QPushButton:disabled { background-color: #cccccc; }
        """)
        button_layout.addWidget(self.install_btn)

        self.close_btn = QPushButton("关闭")
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setFixedSize(120, 35)
        button_layout.addWidget(self.close_btn)
        button_layout.addStretch()
        layout.addLayout(button_layout)

        self.setLayout(layout)

    def check_current_environment(self):
        if UnifiedEnvironmentChecker.check_java():
            version = UnifiedEnvironmentChecker.get_java_version()
            self.java_status.setText(f"✓ Java - {version}")
            self.java_status.setStyleSheet("color: #4CAF50;")
            self.java_check.setChecked(False)
        else:
            self.java_status.setText("✗ Java - 未安装")
            self.java_status.setStyleSheet("color: #F44336;")

        if UnifiedEnvironmentChecker.check_maven():
            version = UnifiedEnvironmentChecker.get_maven_version()
            self.maven_status.setText(f"✓ Maven - {version}")
            self.maven_status.setStyleSheet("color: #4CAF50;")
            self.maven_check.setChecked(False)
        else:
            self.maven_status.setText("✗ Maven - 未安装")
            self.maven_status.setStyleSheet("color: #F44336;")

        if UnifiedEnvironmentChecker.check_gradle():
            version = UnifiedEnvironmentChecker.get_gradle_version()
            self.gradle_status.setText(f"✓ Gradle - {version}")
            self.gradle_status.setStyleSheet("color: #4CAF50;")
            self.gradle_check.setChecked(False)
        else:
            self.gradle_status.setText("✗ Gradle - 未安装")
            self.gradle_status.setStyleSheet("color: #F44336;")

        if UnifiedEnvironmentChecker.check_launch4j():
            launch4j_path = os.environ.get('LAUNCH4J_HOME', '')
            self.launch4j_status.setText(f"✓ Launch4j - {launch4j_path}")
            self.launch4j_status.setStyleSheet("color: #4CAF50;")
            self.launch4j_check.setChecked(False)
        else:
            self.launch4j_status.setText("✗ Launch4j - 未配置")
            self.launch4j_status.setStyleSheet("color: #F44336;")

    def start_setup(self):
        components = []
        if self.java_check.isChecked():
            components.append("java")
        if self.maven_check.isChecked():
            components.append("maven")
        if self.gradle_check.isChecked():
            components.append("gradle")
        if self.launch4j_check.isChecked():
            components.append("launch4j")

        if not components:
            QMessageBox.information(self, "提示", "所有组件已安装，无需配置！")
            return

        self.install_btn.setEnabled(False)
        self.log_text.clear()

        self.setup_thread = JavaEnvironmentSetupThread(components)
        self.setup_thread.log_signal.connect(self.append_log)
        self.setup_thread.progress_signal.connect(self.update_progress)
        self.setup_thread.download_progress.connect(self.update_download_progress)
        self.setup_thread.finished.connect(self.on_setup_finished)
        self.setup_thread.start()

    def append_log(self, text):
        color = QColor("#d4d4d4")
        if text.startswith("✓"):
            color = QColor("#4CAF50")
        elif text.startswith("✗"):
            color = QColor("#F44336")
        elif text.startswith(">>>"):
            color = QColor("#FF9800")
        elif text.startswith("⚠"):
            color = QColor("#FFC107")
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        cursor.insertText(text + "\n", fmt)
        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    def update_progress(self, value, status):
        self.progress_bar.setValue(value)
        if status:
            self.status_label.setText(status)

    def update_download_progress(self, current, total):
        if total > 0:
            percent = int(current * 100 / total)
            self.progress_bar.setValue(percent)
            self.status_label.setText(f"下载中... {current / 1024 / 1024:.2f}/{total / 1024 / 1024:.2f} MB")

    def on_setup_finished(self, success, message):
        self.install_btn.setEnabled(True)
        if success:
            QMessageBox.information(self, "成功", f"环境配置完成！\n\n{message}\n\n请重启程序以应用新的环境变量。")
        else:
            QMessageBox.warning(self, "警告", f"环境配置遇到问题：\n{message}")
        self.check_current_environment()


class PythonInstallProgressDialog(QDialog):
    """Python 环境安装进度对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("安装环境依赖")
        self.setFixedSize(600, 400)
        self.setModal(True)

        layout = QVBoxLayout()
        title = QLabel("正在安装所需环境...")
        title.setFont(QFont("Arial", 12, QFont.Bold))
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("准备中...")
        self.status_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.status_label)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        self.log_text.setStyleSheet("background-color: #1e1e1e; color: #d4d4d4;")
        layout.addWidget(self.log_text)

        self.ok_btn = QPushButton("确定")
        self.ok_btn.setEnabled(False)
        self.ok_btn.clicked.connect(self.accept)
        layout.addWidget(self.ok_btn)

        self.setLayout(layout)

    def append_log(self, text):
        self.log_text.append(text)

    def update_progress(self, value, status=""):
        self.progress_bar.setValue(value)
        if status:
            self.status_label.setText(status)

    def enable_ok_button(self):
        self.ok_btn.setEnabled(True)


# ===========================================================================
# 主窗口
# ===========================================================================

class UnifiedPackagerGUI(QMainWindow):

    def __init__(self):
        super().__init__()
        self.log_signal = LogSignal()

        # 连接信号
        self.log_signal.log_signal.connect(self.append_log)
        self.log_signal.progress_signal.connect(self.update_progress)
        self.log_signal.status_signal.connect(self.update_status)
        self.log_signal.install_finished.connect(self.on_install_finished)
        self.log_signal.dialog_log_signal.connect(self._safe_dialog_log)
        self.log_signal.enable_ok_signal.connect(self._safe_enable_ok)

        self.progress_dialog = None

        # Python 专用状态
        self.py_file_path = ""
        self.icon_path = ""
        self.output_dir = ""
        self._pack_mode_obfuscate = False
        self._pack_mode_encrypt = False
        self._pack_clean = True

        # Go 专用状态
        self.go_project_dir = ""
        self.go_icon_path = ""
        self.go_output_dir = ""

        # Java 专用状态
        self.java_project_dir = ""
        self.java_icon_path = ""
        self.java_output_dir = ""

        self.init_ui()
        QTimer.singleShot(500, self.check_environment_on_startup)

    # ---- 线程安全辅助 -------------------------------------------------------

    def _safe_dialog_log(self, text):
        if self.progress_dialog and self.progress_dialog.isVisible():
            self.progress_dialog.append_log(text)

    def _safe_enable_ok(self):
        if self.progress_dialog and self.progress_dialog.isVisible():
            self.progress_dialog.enable_ok_button()

    def check_environment_on_startup(self):
        self.check_environment()

    # ---- UI 初始化 ----------------------------------------------------------

    def init_ui(self):
        self.setWindowTitle("多语言一键打包工具 v1.0")
        self.setMinimumSize(850, 920)
        self.resize(870, 940)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setSpacing(8)

        # ===== 语言选择 =====
        lang_group = QGroupBox("选择打包语言")
        lang_layout = QHBoxLayout()
        lang_layout.addWidget(QLabel("目标语言:"))
        self.lang_combo = QComboBox()
        self.lang_combo.addItems(["Python", "Go", "Java"])
        self.lang_combo.currentIndexChanged.connect(self._on_lang_changed)
        lang_layout.addWidget(self.lang_combo)
        lang_layout.addStretch()
        lang_group.setLayout(lang_layout)
        main_layout.addWidget(lang_group)

        # ===== 环境状态栏 =====
        env_layout = QHBoxLayout()
        env_layout.addWidget(QLabel("环境状态:"))
        self.env_status_label = QLabel()
        self._update_env_status_display()
        env_layout.addWidget(self.env_status_label)
        env_layout.addStretch()

        self.check_env_btn = QPushButton("检查环境")
        self.check_env_btn.clicked.connect(self.check_environment)
        env_layout.addWidget(self.check_env_btn)

        self.setup_env_btn = QPushButton("一键配置环境")
        self.setup_env_btn.clicked.connect(self.show_environment_setup)
        self.setup_env_btn.setStyleSheet("""
            QPushButton { background-color: #2196F3; color: white;
                          padding: 5px 10px; border-radius: 3px; }
            QPushButton:hover { background-color: #1976D2; }
        """)
        env_layout.addWidget(self.setup_env_btn)

        self.guide_btn = QPushButton("配置指南")
        self.guide_btn.clicked.connect(self.show_environment_guide)
        env_layout.addWidget(self.guide_btn)

        main_layout.addLayout(env_layout)

        separator = QLabel()
        separator.setFixedHeight(1)
        separator.setStyleSheet("background-color: #cccccc;")
        main_layout.addWidget(separator)

        # ===== 语言专属面板（QStackedWidget）=====
        self.stack = QStackedWidget()
        self._build_python_panel()
        self._build_go_panel()
        self._build_java_panel()
        main_layout.addWidget(self.stack)

        # ===== 打包按钮 =====
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.pack_btn = QPushButton("开始打包")
        self.pack_btn.clicked.connect(self.start_packaging)
        self.pack_btn.setFixedSize(150, 40)
        self.pack_btn.setStyleSheet("""
            QPushButton { background-color: #4CAF50; color: white;
                          font-weight: bold; font-size: 14px;
                          padding: 8px 16px; border-radius: 4px; }
            QPushButton:hover { background-color: #45a049; }
            QPushButton:disabled { background-color: #cccccc; }
        """)
        btn_layout.addWidget(self.pack_btn)
        btn_layout.addStretch()
        main_layout.addLayout(btn_layout)

        # ===== 日志区域 =====
        log_header = QHBoxLayout()
        log_header.addWidget(QLabel("实时日志输出:"))
        log_header.addStretch()

        self.export_log_btn = QPushButton("导出日志")
        self.export_log_btn.setFixedHeight(26)
        self.export_log_btn.clicked.connect(self.export_log)
        self.export_log_btn.setStyleSheet("QPushButton { padding: 2px 8px; border-radius: 3px; }")
        log_header.addWidget(self.export_log_btn)

        self.open_output_btn = QPushButton("打开输出目录")
        self.open_output_btn.setFixedHeight(26)
        self.open_output_btn.setEnabled(False)
        self.open_output_btn.clicked.connect(self.open_output_dir)
        self.open_output_btn.setStyleSheet("QPushButton { padding: 2px 8px; border-radius: 3px; }")
        log_header.addWidget(self.open_output_btn)
        main_layout.addLayout(log_header)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 9))
        self.log_text.setStyleSheet("""
            QTextEdit { background-color: #1e1e1e; color: #d4d4d4;
                        border: 1px solid #333333; border-radius: 3px; }
        """)
        main_layout.addWidget(self.log_text)

        self.statusBar().showMessage("就绪")
        self._last_output_dir = ""

    # ---- Python 面板 --------------------------------------------------------

    def _build_python_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(6)

        # 文件设置
        file_group = QGroupBox("文件设置")
        file_layout = QVBoxLayout()

        py_layout = QHBoxLayout()
        py_layout.addWidget(QLabel("主Python文件:"))
        self.py_file_edit = QLineEdit()
        self.py_file_edit.setPlaceholderText("选择要打包的.py文件...")
        py_layout.addWidget(self.py_file_edit)
        self.py_file_btn = QPushButton("浏览")
        self.py_file_btn.clicked.connect(self._select_py_file)
        py_layout.addWidget(self.py_file_btn)
        file_layout.addLayout(py_layout)

        icon_layout = QHBoxLayout()
        icon_layout.addWidget(QLabel("图标文件:"))
        self.py_icon_edit = QLineEdit()
        self.py_icon_edit.setPlaceholderText("选择.ico图标文件（可选）...")
        icon_layout.addWidget(self.py_icon_edit)
        self.py_icon_btn = QPushButton("浏览")
        self.py_icon_btn.clicked.connect(self._select_py_icon)
        icon_layout.addWidget(self.py_icon_btn)
        file_layout.addLayout(icon_layout)

        output_layout = QHBoxLayout()
        output_layout.addWidget(QLabel("输出目录:"))
        self.py_output_dir_edit = QLineEdit()
        self.py_output_dir_edit.setPlaceholderText("默认：与源代码同目录")
        output_layout.addWidget(self.py_output_dir_edit)
        self.py_output_dir_btn = QPushButton("浏览")
        self.py_output_dir_btn.clicked.connect(self._select_py_output_dir)
        output_layout.addWidget(self.py_output_dir_btn)
        file_layout.addLayout(output_layout)

        file_group.setLayout(file_layout)
        layout.addWidget(file_group)

        # 打包模式
        mode_group = QGroupBox("打包模式")
        mode_layout = QVBoxLayout()

        self.normal_radio = QRadioButton("普通打包 (PyInstaller)")
        self.normal_radio.setChecked(True)
        mode_layout.addWidget(self.normal_radio)

        self.obfuscate_radio = QRadioButton("混淆打包 (代码混淆 + 反调试)")
        mode_layout.addWidget(self.obfuscate_radio)

        self.encrypt_radio = QRadioButton("加密打包 (字节码加密)")
        mode_layout.addWidget(self.encrypt_radio)

        mode_hint = QLabel(
            "提示：\n"
            "• 混淆打包：免费，重命名变量/函数，添加反调试检测\n"
            "• 加密打包：免费，编译为字节码后加密，运行时解密执行\n"
            "• 如需更强保护，建议使用 PyArmor 或 Nuitka"
        )
        mode_hint.setStyleSheet("color: #666666; font-size: 11px;")
        mode_hint.setWordWrap(True)
        mode_layout.addWidget(mode_hint)
        mode_group.setLayout(mode_layout)
        layout.addWidget(mode_group)

        # 附加选项
        option_layout = QHBoxLayout()
        self.py_clean_check = QCheckBox("自动清理冗余文件，仅保留最终EXE")
        self.py_clean_check.setChecked(True)
        option_layout.addWidget(self.py_clean_check)
        option_layout.addStretch()
        layout.addLayout(option_layout)

        layout.addStretch()
        self.stack.addWidget(panel)

    # ---- Go 面板 ------------------------------------------------------------

    def _build_go_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(6)

        # 项目设置
        file_group = QGroupBox("项目设置")
        file_layout = QVBoxLayout()

        project_layout = QHBoxLayout()
        project_layout.addWidget(QLabel("项目目录:"))
        self.go_project_dir_edit = QLineEdit()
        self.go_project_dir_edit.setPlaceholderText("选择Go项目根目录(包含go.mod)...")
        project_layout.addWidget(self.go_project_dir_edit)
        self.go_project_dir_btn = QPushButton("浏览")
        self.go_project_dir_btn.clicked.connect(self._select_go_project_dir)
        project_layout.addWidget(self.go_project_dir_btn)
        file_layout.addLayout(project_layout)

        main_file_layout = QHBoxLayout()
        main_file_layout.addWidget(QLabel("主文件:"))
        self.go_main_file_edit = QLineEdit()
        self.go_main_file_edit.setPlaceholderText("main.go (默认)")
        main_file_layout.addWidget(self.go_main_file_edit)
        self.go_detect_main_btn = QPushButton("自动检测")
        self.go_detect_main_btn.clicked.connect(self._go_detect_main_file)
        main_file_layout.addWidget(self.go_detect_main_btn)
        file_layout.addLayout(main_file_layout)

        output_name_layout = QHBoxLayout()
        output_name_layout.addWidget(QLabel("输出名称:"))
        self.go_output_name_edit = QLineEdit()
        self.go_output_name_edit.setPlaceholderText("可执行文件名(默认使用目录名)")
        output_name_layout.addWidget(self.go_output_name_edit)
        file_layout.addLayout(output_name_layout)

        icon_layout = QHBoxLayout()
        icon_layout.addWidget(QLabel("图标文件:"))
        self.go_icon_edit = QLineEdit()
        self.go_icon_edit.setPlaceholderText("选择.ico图标文件(Windows)...")
        icon_layout.addWidget(self.go_icon_edit)
        self.go_icon_btn = QPushButton("浏览")
        self.go_icon_btn.clicked.connect(self._select_go_icon)
        icon_layout.addWidget(self.go_icon_btn)
        file_layout.addLayout(icon_layout)

        output_layout = QHBoxLayout()
        output_layout.addWidget(QLabel("输出目录:"))
        self.go_output_dir_edit = QLineEdit()
        self.go_output_dir_edit.setPlaceholderText("默认：项目目录下的dist")
        output_layout.addWidget(self.go_output_dir_edit)
        self.go_output_dir_btn = QPushButton("浏览")
        self.go_output_dir_btn.clicked.connect(self._select_go_output_dir)
        output_layout.addWidget(self.go_output_dir_btn)
        file_layout.addLayout(output_layout)

        file_group.setLayout(file_layout)
        layout.addWidget(file_group)

        # 编译选项
        build_group = QGroupBox("编译选项")
        build_layout = QVBoxLayout()

        platform_layout = QHBoxLayout()
        platform_layout.addWidget(QLabel("目标系统:"))
        self.go_os_combo = QComboBox()
        self.go_os_combo.addItems(["当前系统", "windows", "linux", "darwin"])
        self.go_os_combo.currentTextChanged.connect(self._go_on_platform_changed)
        platform_layout.addWidget(self.go_os_combo)

        platform_layout.addWidget(QLabel("目标架构:"))
        self.go_arch_combo = QComboBox()
        self.go_arch_combo.addItems(["amd64", "386", "arm64", "arm"])
        platform_layout.addWidget(self.go_arch_combo)
        build_layout.addLayout(platform_layout)

        opt_layout = QHBoxLayout()
        self.go_ldflags_edit = QLineEdit()
        self.go_ldflags_edit.setPlaceholderText("-s -w (减小体积)")
        self.go_ldflags_edit.setText("-s -w")
        opt_layout.addWidget(QLabel("ldflags:"))
        opt_layout.addWidget(self.go_ldflags_edit)
        build_layout.addLayout(opt_layout)

        options_layout = QHBoxLayout()
        self.go_cgo_check = QCheckBox("启用CGO")
        options_layout.addWidget(self.go_cgo_check)
        self.go_race_check = QCheckBox("竞态检测(-race)")
        options_layout.addWidget(self.go_race_check)
        self.go_trimpath_check = QCheckBox("去除路径信息(-trimpath)")
        self.go_trimpath_check.setChecked(True)
        options_layout.addWidget(self.go_trimpath_check)
        options_layout.addStretch()
        build_layout.addLayout(options_layout)

        build_group.setLayout(build_layout)
        layout.addWidget(build_group)

        # 打包选项
        pack_group = QGroupBox("打包选项")
        pack_layout = QVBoxLayout()

        self.go_upx_check = QCheckBox("使用UPX压缩可执行文件")
        pack_layout.addWidget(self.go_upx_check)

        compress_layout = QHBoxLayout()
        compress_layout.addWidget(QLabel("UPX压缩级别:"))
        self.go_upx_level_combo = QComboBox()
        self.go_upx_level_combo.addItems(["--best", "-9", "-8", "-7", "-6", "-5", "-4", "-3", "-2", "-1"])
        self.go_upx_level_combo.setCurrentText("--best")
        compress_layout.addWidget(self.go_upx_level_combo)
        compress_layout.addStretch()
        pack_layout.addLayout(compress_layout)

        self.go_copy_resources_check = QCheckBox("复制资源文件到输出目录")
        self.go_copy_resources_check.setChecked(True)
        pack_layout.addWidget(self.go_copy_resources_check)

        pack_group.setLayout(pack_layout)
        layout.addWidget(pack_group)

        # 附加选项
        option_layout = QHBoxLayout()
        self.go_clean_check = QCheckBox("打包前清理")
        self.go_clean_check.setChecked(True)
        option_layout.addWidget(self.go_clean_check)
        self.go_tidy_check = QCheckBox("执行go mod tidy")
        self.go_tidy_check.setChecked(True)
        option_layout.addWidget(self.go_tidy_check)
        option_layout.addStretch()
        layout.addLayout(option_layout)

        layout.addStretch()
        self.stack.addWidget(panel)

    # ---- Java 面板 ----------------------------------------------------------

    def _build_java_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setSpacing(6)

        # 项目类型
        project_type_group = QGroupBox("项目类型")
        project_type_layout = QHBoxLayout()
        project_type_layout.addWidget(QLabel("构建工具:"))
        self.java_project_type_combo = QComboBox()
        self.java_project_type_combo.addItems(["Maven项目", "Gradle项目", "普通Java项目"])
        project_type_layout.addWidget(self.java_project_type_combo)
        project_type_layout.addStretch()
        project_type_group.setLayout(project_type_layout)
        layout.addWidget(project_type_group)

        # 项目设置
        file_group = QGroupBox("项目设置")
        file_layout = QVBoxLayout()

        project_layout = QHBoxLayout()
        project_layout.addWidget(QLabel("项目目录:"))
        self.java_project_dir_edit = QLineEdit()
        self.java_project_dir_edit.setPlaceholderText("选择Java项目根目录...")
        project_layout.addWidget(self.java_project_dir_edit)
        self.java_project_dir_btn = QPushButton("浏览")
        self.java_project_dir_btn.clicked.connect(self._select_java_project_dir)
        project_layout.addWidget(self.java_project_dir_btn)
        file_layout.addLayout(project_layout)

        main_class_layout = QHBoxLayout()
        main_class_layout.addWidget(QLabel("主类:"))
        self.java_main_class_edit = QLineEdit()
        self.java_main_class_edit.setPlaceholderText("例如: com.example.Main")
        main_class_layout.addWidget(self.java_main_class_edit)
        self.java_detect_main_btn = QPushButton("自动检测")
        self.java_detect_main_btn.clicked.connect(self._java_detect_main_class)
        main_class_layout.addWidget(self.java_detect_main_btn)
        file_layout.addLayout(main_class_layout)

        icon_layout = QHBoxLayout()
        icon_layout.addWidget(QLabel("图标文件:"))
        self.java_icon_edit = QLineEdit()
        self.java_icon_edit.setPlaceholderText("选择.ico图标文件（打包EXE时使用）...")
        icon_layout.addWidget(self.java_icon_edit)
        self.java_icon_btn = QPushButton("浏览")
        self.java_icon_btn.clicked.connect(self._select_java_icon)
        icon_layout.addWidget(self.java_icon_btn)
        file_layout.addLayout(icon_layout)

        output_layout = QHBoxLayout()
        output_layout.addWidget(QLabel("输出目录:"))
        self.java_output_dir_edit = QLineEdit()
        self.java_output_dir_edit.setPlaceholderText("默认：项目目录下的target或build")
        output_layout.addWidget(self.java_output_dir_edit)
        self.java_output_dir_btn = QPushButton("浏览")
        self.java_output_dir_btn.clicked.connect(self._select_java_output_dir)
        output_layout.addWidget(self.java_output_dir_btn)
        file_layout.addLayout(output_layout)

        file_group.setLayout(file_layout)
        layout.addWidget(file_group)

        # 打包格式
        format_group = QGroupBox("打包格式")
        format_layout = QVBoxLayout()

        self.java_jar_radio = QRadioButton("JAR包 (可执行JAR)")
        self.java_jar_radio.setChecked(True)
        format_layout.addWidget(self.java_jar_radio)

        self.java_exe_radio = QRadioButton("EXE文件 (需要Launch4j)")
        format_layout.addWidget(self.java_exe_radio)

        format_hint = QLabel("提示：打包EXE需要先安装配置Launch4j，点击「一键配置环境」自动安装")
        format_hint.setStyleSheet("color: #666666; font-size: 11px;")
        format_hint.setWordWrap(True)
        format_layout.addWidget(format_hint)

        format_group.setLayout(format_layout)
        layout.addWidget(format_group)

        # JAR打包选项
        jar_options_group = QGroupBox("JAR打包选项")
        jar_options_layout = QVBoxLayout()

        self.java_include_deps_check = QCheckBox("包含依赖库")
        self.java_include_deps_check.setChecked(True)
        jar_options_layout.addWidget(self.java_include_deps_check)

        self.java_include_resources_check = QCheckBox("包含资源文件")
        self.java_include_resources_check.setChecked(True)
        jar_options_layout.addWidget(self.java_include_resources_check)

        jar_options_group.setLayout(jar_options_layout)
        layout.addWidget(jar_options_group)

        # 附加选项
        option_layout = QHBoxLayout()
        self.java_clean_check = QCheckBox("打包前清理旧文件")
        self.java_clean_check.setChecked(True)
        option_layout.addWidget(self.java_clean_check)
        option_layout.addStretch()
        layout.addLayout(option_layout)

        layout.addStretch()
        self.stack.addWidget(panel)

    # ---- 语言切换 ------------------------------------------------------------

    def _on_lang_changed(self, index):
        self.stack.setCurrentIndex(index)
        self._update_env_status_display()

    def _current_lang(self):
        return self.lang_combo.currentText()

    # ---- 文件选择（Python）---------------------------------------------------

    def _select_py_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择Python文件", "", "Python Files (*.py)"
        )
        if file_path:
            self.py_file_path = file_path
            self.py_file_edit.setText(file_path)

    def _select_py_icon(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择图标文件", "", "Icon Files (*.ico)"
        )
        if file_path:
            self.icon_path = file_path
            self.py_icon_edit.setText(file_path)

    def _select_py_output_dir(self):
        default_dir = str(Path(self.py_file_path).parent) if self.py_file_path else ""
        dir_path = QFileDialog.getExistingDirectory(self, "选择EXE输出目录", default_dir)
        if dir_path:
            self.output_dir = dir_path
            self.py_output_dir_edit.setText(dir_path)

    # ---- 文件选择（Go）-------------------------------------------------------

    def _select_go_project_dir(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择Go项目目录")
        if dir_path:
            self.go_project_dir = dir_path
            self.go_project_dir_edit.setText(dir_path)

    def _go_detect_main_file(self):
        if not self.go_project_dir:
            QMessageBox.warning(self, "警告", "请先选择项目目录！")
            return
        project_path = Path(self.go_project_dir)
        # 查找含 main 函数的 .go 文件
        for go_file in project_path.glob("*.go"):
            try:
                content = go_file.read_text(encoding='utf-8', errors='ignore')
                if 'func main()' in content:
                    self.go_main_file_edit.setText(go_file.name)
                    self.log(f"✓ 检测到主文件: {go_file.name}")
                    return
            except Exception:
                pass
        self.log("⚠ 未检测到含 func main() 的文件，将使用默认 main.go")

    def _select_go_icon(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择图标文件", "", "Icon Files (*.ico)"
        )
        if file_path:
            self.go_icon_path = file_path
            self.go_icon_edit.setText(file_path)

    def _select_go_output_dir(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if dir_path:
            self.go_output_dir = dir_path
            self.go_output_dir_edit.setText(dir_path)

    def _go_on_platform_changed(self, text):
        if text == "windows":
            self.go_icon_edit.setEnabled(True)
            self.go_icon_btn.setEnabled(True)
        else:
            self.go_icon_edit.setEnabled(False)
            self.go_icon_btn.setEnabled(False)

    # ---- 文件选择（Java）-----------------------------------------------------

    def _select_java_project_dir(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择Java项目目录")
        if dir_path:
            self.java_project_dir = dir_path
            self.java_project_dir_edit.setText(dir_path)

    def _java_detect_main_class(self):
        """[FIX-4] 实现 Java 主类自动检测"""
        if not self.java_project_dir:
            QMessageBox.warning(self, "警告", "请先选择项目目录！")
            return
        project_path = Path(self.java_project_dir)
        found_classes = []
        scanned_files = set()  # [BUGFIX] 防止同一文件被多次扫描

        # 优先级：src/main/java > src（避免 src 重复扫描 src/main/java 下的文件，
        # 导致同一类被推算出错误的全限定类名，例如 main.java.com.example.Main）
        src_dirs = [
            project_path / "src" / "main" / "java",
            project_path / "src",
        ]
        for src_dir in src_dirs:
            if not src_dir.exists():
                continue
            for java_file in src_dir.rglob("*.java"):
                # 跳过已被更具体的 src_dir 扫描过的文件
                if java_file in scanned_files:
                    continue
                scanned_files.add(java_file)
                try:
                    content = java_file.read_text(encoding='utf-8', errors='ignore')
                    if 'public static void main' in content:
                        # 推算全限定类名
                        rel = java_file.relative_to(src_dir)
                        class_name = str(rel.with_suffix('')).replace(os.sep, '.')
                        # 去掉 Windows 路径分隔符的残留
                        class_name = class_name.replace('/', '.')
                        found_classes.append(class_name)
                except Exception:
                    pass

        if found_classes:
            if len(found_classes) == 1:
                self.java_main_class_edit.setText(found_classes[0])
                self.log(f"✓ 检测到主类: {found_classes[0]}")
            else:
                self.java_main_class_edit.setText(found_classes[0])
                self.log(f"✓ 检测到多个含 main 的类，已选择第一个: {found_classes[0]}")
                for cls in found_classes[1:]:
                    self.log(f"  备选: {cls}")
        else:
            self.log("⚠ 未检测到含 public static void main 的类")

    def _select_java_icon(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "选择图标文件", "", "Icon Files (*.ico)"
        )
        if file_path:
            self.java_icon_path = file_path
            self.java_icon_edit.setText(file_path)

    def _select_java_output_dir(self):
        dir_path = QFileDialog.getExistingDirectory(self, "选择输出目录")
        if dir_path:
            self.java_output_dir = dir_path
            self.java_output_dir_edit.setText(dir_path)

    # ---- 环境状态 ------------------------------------------------------------

    def _update_env_status_display(self):
        lang = self._current_lang()
        if lang == "Python":
            missing = UnifiedEnvironmentChecker.get_missing_packages()
            if not missing:
                self.env_status_label.setText("✓ 环境完整")
                self.env_status_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            else:
                self.env_status_label.setText(f"⚠ 缺少 {len(missing)} 个依赖")
                self.env_status_label.setStyleSheet("color: #FF9800; font-weight: bold;")
        elif lang == "Go":
            go_ok = UnifiedEnvironmentChecker.check_go()
            gcc_ok = UnifiedEnvironmentChecker.check_gcc()
            upx_ok = UnifiedEnvironmentChecker.check_upx()
            parts = []
            parts.append("✓ Go" if go_ok else "✗ Go")
            parts.append("✓ GCC" if gcc_ok else "⚠ GCC")
            parts.append("✓ UPX" if upx_ok else "✗ UPX")
            self.env_status_label.setText("  ".join(parts))
            if go_ok:
                self.env_status_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            else:
                self.env_status_label.setStyleSheet("color: #F44336; font-weight: bold;")
        elif lang == "Java":
            java_ok = UnifiedEnvironmentChecker.check_java()
            maven_ok = UnifiedEnvironmentChecker.check_maven()
            gradle_ok = UnifiedEnvironmentChecker.check_gradle()
            parts = []
            parts.append("✓ Java" if java_ok else "✗ Java")
            parts.append("✓ Maven" if maven_ok else "✗ Maven")
            parts.append("✓ Gradle" if gradle_ok else "✗ Gradle")
            self.env_status_label.setText("  ".join(parts))
            if java_ok:
                self.env_status_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            else:
                self.env_status_label.setStyleSheet("color: #F44336; font-weight: bold;")

    def check_environment(self):
        self.log_text.clear()
        self.log("=" * 50)
        self.log("开始检查环境...")
        lang = self._current_lang()

        if lang == "Python":
            self._check_python_env()
        elif lang == "Go":
            self._check_go_env()
        elif lang == "Java":
            self._check_java_env()

        self._update_env_status_display()

    def _check_python_env(self):
        if UnifiedEnvironmentChecker.check_pip():
            self.log("✓ pip 可用")
            try:
                result = subprocess.run(
                    [sys.executable, "-m", "pip", "--version"],
                    capture_output=True, text=True
                )
                self.log(f"  {result.stdout.strip()}")
            except Exception:
                pass
        else:
            self.log("✗ pip 不可用，请确保Python安装正确", "ERROR")

        modules = {'PyInstaller': 'pyinstaller'}
        for module, package in modules.items():
            if UnifiedEnvironmentChecker.check_module(module):
                self.log(f"✓ {package} 已安装")
            else:
                self.log(f"✗ {package} 未安装", "ERROR")

    def _check_go_env(self):
        if UnifiedEnvironmentChecker.check_go():
            version = UnifiedEnvironmentChecker.get_go_version()
            self.log(f"✓ Go 可用: {version}")
            go_env = UnifiedEnvironmentChecker.get_go_env()
            if go_env:
                gopath = go_env.get('GOPATH', '')
                goproxy = go_env.get('GOPROXY', '')
                if gopath:
                    self.log(f"  GOPATH: {gopath}")
                if goproxy:
                    self.log(f"  GOPROXY: {goproxy}")
        else:
            self.log("✗ Go 未安装", "ERROR")

        if UnifiedEnvironmentChecker.check_gcc():
            self.log("✓ GCC 可用 (支持CGO)")
        else:
            self.log("⚠ GCC 不可用 (CGO功能受限)", "WARNING")

        if UnifiedEnvironmentChecker.check_upx():
            self.log("✓ UPX 可用 (支持压缩)")
        else:
            self.log("⚠ UPX 不可用 (无法压缩可执行文件)", "WARNING")

    def _check_java_env(self):
        if UnifiedEnvironmentChecker.check_java():
            version = UnifiedEnvironmentChecker.get_java_version()
            self.log(f"✓ Java 可用: {version}")
        else:
            self.log("✗ Java 未安装", "ERROR")

        if UnifiedEnvironmentChecker.check_maven():
            version = UnifiedEnvironmentChecker.get_maven_version()
            self.log(f"✓ Maven 可用: {version}")
        else:
            self.log("⚠ Maven 未安装", "WARNING")

        if UnifiedEnvironmentChecker.check_gradle():
            version = UnifiedEnvironmentChecker.get_gradle_version()
            self.log(f"✓ Gradle 可用: {version}")
        else:
            self.log("⚠ Gradle 未安装", "WARNING")

        if UnifiedEnvironmentChecker.check_launch4j():
            self.log("✓ Launch4j 可用 (支持EXE打包)")
        else:
            self.log("⚠ Launch4j 未配置 (无法打包EXE)", "WARNING")

    # ---- 环境配置 ------------------------------------------------------------

    def show_environment_setup(self):
        lang = self._current_lang()
        if lang == "Python":
            self.install_python_environment()
        elif lang == "Go":
            dialog = GoEnvironmentConfigDialog(self)
            dialog.exec_()
            self._update_env_status_display()
            self.check_environment()
        elif lang == "Java":
            dialog = JavaEnvironmentConfigDialog(self)
            dialog.exec_()
            self._update_env_status_display()
            self.check_environment()

    def show_environment_guide(self):
        lang = self._current_lang()
        if lang == "Python":
            guide = """Python 打包环境配置指南

1. 安装 Python 3.7+
   https://www.python.org/downloads/

2. 安装 PyInstaller
   pip install pyinstaller

3. (可选) 安装 UPX 压缩工具
   https://upx.github.io/

4. 配置环境变量
   确保 Python 和 pip 在 PATH 中"""
        elif lang == "Go":
            guide = """Go 打包环境配置指南

1. 安装 Go 1.19+
   https://go.dev/dl/
   或中国镜像: https://golang.google.cn/dl/

2. 配置 GOPROXY (加速下载)
   go env -w GOPROXY=https://goproxy.cn,direct

3. (可选) 安装 GCC (CGO支持)
   Ubuntu: sudo apt install gcc
   macOS: xcode-select --install
   Windows: 安装 MinGW-w64

4. (可选) 安装 UPX (压缩可执行文件)
   https://upx.github.io/

5. (可选) 安装 MinGW (Windows交叉编译)
   Ubuntu: sudo apt install mingw-w64"""
        elif lang == "Java":
            guide = """Java 打包环境配置指南

1. 安装 JDK 8+
   https://adoptium.net/
   或 Oracle: https://www.oracle.com/java/technologies/downloads/

2. 安装 Maven (推荐)
   https://maven.apache.org/download.cgi
   配置 PATH 和 MAVEN_HOME

3. (可选) 安装 Gradle
   https://gradle.org/install/

4. (可选) 安装 Launch4j (EXE打包)
   https://launch4j.sourceforge.net/
   设置 LAUNCH4J_HOME 环境变量

5. 配置环境变量
   JAVA_HOME, MAVEN_HOME, PATH"""

        msg = QMessageBox(self)
        msg.setWindowTitle("配置指南")
        msg.setText(guide)
        msg.exec_()

    # ---- Python 环境安装 -----------------------------------------------------

    def install_python_environment(self):
        self.progress_dialog = PythonInstallProgressDialog(self)
        self.progress_dialog.show()
        QTimer.singleShot(100, self._python_install_thread)

    def _python_install_thread(self):
        try:
            self.log_signal.progress_signal.emit(10, "正在检查环境...")
            self.log_signal.dialog_log_signal.emit(">>> 检查环境...")

            missing = UnifiedEnvironmentChecker.get_missing_packages()
            if not missing:
                self.log_signal.dialog_log_signal.emit("✓ 所有依赖已安装")
                self.log_signal.progress_signal.emit(100, "安装完成")
                self.log_signal.enable_ok_signal.emit()
                self.log_signal.install_finished.emit(True, "所有依赖已安装")
                return

            self.log_signal.progress_signal.emit(30, "正在安装依赖...")
            self.log_signal.dialog_log_signal.emit(f">>> 安装: {', '.join(missing)}")

            success, msg = self._run_pip_install(missing)
            if success:
                self.log_signal.dialog_log_signal.emit("✓ 安装成功")
            else:
                self.log_signal.dialog_log_signal.emit(f"✗ 安装失败: {msg}")

            self.log_signal.progress_signal.emit(90, "验证安装...")
            missing_after = UnifiedEnvironmentChecker.get_missing_packages()
            if missing_after:
                self.log_signal.install_finished.emit(
                    False, f"部分包安装失败: {', '.join(missing_after)}"
                )
            else:
                self.log_signal.install_finished.emit(True, "所有依赖安装成功")

            self.log_signal.progress_signal.emit(100, "安装完成")
            self.log_signal.enable_ok_signal.emit()
        except Exception as e:
            self.log_signal.install_finished.emit(False, str(e))
            self.log_signal.enable_ok_signal.emit()

    def _run_pip_install(self, packages):
        mirrors = [
            {"name": "清华镜像", "url": "https://pypi.tuna.tsinghua.edu.cn/simple"},
            {"name": "阿里云镜像", "url": "https://mirrors.aliyun.com/pypi/simple/"},
            {"name": "豆瓣镜像", "url": "https://pypi.doubanio.com/simple/"},
            {"name": "官方源", "url": "https://pypi.org/simple/"},
        ]

        for source in mirrors:
            process = None  # [BUGFIX] 预初始化，避免 Popen 抛异常时 process 未定义
            try:
                cmd = [
                    sys.executable, "-m", "pip", "install",
                    "-i", source["url"],
                    "--trusted-host", source["url"].split("//")[1].split("/")[0],
                ] + packages

                process = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding='utf-8', errors='replace',
                    creationflags=_CREATE_NO_WINDOW
                )

                while True:
                    line = process.stdout.readline()
                    if not line:
                        if process.poll() is not None:
                            break
                        continue
                    line = line.strip()
                    if line:
                        self.log_signal.dialog_log_signal.emit(line)

                if process.returncode == 0:
                    return True, "安装成功"
                else:
                    self.log_signal.dialog_log_signal.emit(
                        f"  {source['name']}安装失败，尝试下一个..."
                    )
            except Exception as e:
                self.log_signal.dialog_log_signal.emit(
                    f"  {source['name']}出错: {str(e)}，尝试下一个..."
                )
                # [BUGFIX] 之前直接访问 process.poll()，若 Popen 抛异常则 process 未定义，
                # 触发 NameError（被外层 except 吞掉，但残留的子进程可能仍在运行）
                try:
                    if process is not None and process.poll() is None:
                        process.kill()
                except Exception:
                    pass

        return False, "所有镜像源都安装失败"

    def on_install_finished(self, success, message):
        if success:
            QMessageBox.information(self, "成功", f"环境安装完成！\n{message}")
        else:
            QMessageBox.warning(
                self, "警告",
                f"环境安装遇到问题：\n{message}\n\n请检查网络连接后重试。"
            )
        self._update_env_status_display()

    # ---- 日志 ----------------------------------------------------------------

    def log(self, message, level="INFO"):
        self.log_signal.log_signal.emit(message, level)

    def append_log(self, text, level="INFO"):
        timestamp = datetime.now().strftime("%H:%M:%S")

        if level == "INFO":
            if text.startswith("✗") or "失败" in text or "错误" in text or "ERROR" in text.upper():
                level = "ERROR"
            elif text.startswith("⚠") or "警告" in text or "WARNING" in text.upper():
                level = "WARNING"
            elif text.startswith("✓") or "成功" in text or "完成" in text:
                level = "SUCCESS"

        level_colors = {
            "ERROR":   QColor("#F44336"),
            "WARNING": QColor("#FFC107"),
            "SUCCESS": QColor("#4CAF50"),
            "INFO":    QColor("#d4d4d4"),
        }
        prefix_colors = {
            ">>>": QColor("#FF9800"),
            "=":   QColor("#2196F3"),
        }

        color = level_colors.get(level, QColor("#d4d4d4"))
        for prefix, c in prefix_colors.items():
            if text.startswith(prefix):
                color = c
                break

        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.End)

        # 时间戳
        ts_fmt = QTextCharFormat()
        ts_fmt.setForeground(QColor("#888888"))
        cursor.insertText(f"[{timestamp}] ", ts_fmt)

        # 内容
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        cursor.insertText(text + "\n", fmt)

        self.log_text.setTextCursor(cursor)
        self.log_text.ensureCursorVisible()

    def update_progress(self, value, status=""):
        pass

    def update_status(self, message):
        self.statusBar().showMessage(message)

    def export_log(self):
        file_path, _ = QFileDialog.getSaveFileName(
            self, "导出日志", "pack_log.txt", "Text Files (*.txt)"
        )
        if file_path:
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(self.log_text.toPlainText())
            self.log(f"✓ 日志已导出到: {file_path}")

    def open_output_dir(self):
        if self._last_output_dir and os.path.isdir(self._last_output_dir):
            if sys.platform == 'win32':
                os.startfile(self._last_output_dir)
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', self._last_output_dir])
            else:
                subprocess.Popen(['xdg-open', self._last_output_dir])

    # ---- 按钮状态 ------------------------------------------------------------

    def _set_buttons_enabled(self, enabled):
        self.pack_btn.setEnabled(enabled)
        self.check_env_btn.setEnabled(enabled)
        self.setup_env_btn.setEnabled(enabled)
        self.guide_btn.setEnabled(enabled)

    # ---- 打包入口 ------------------------------------------------------------

    def start_packaging(self):
        lang = self._current_lang()
        if lang == "Python":
            self._start_python_packaging()
        elif lang == "Go":
            self._start_go_packaging()
        elif lang == "Java":
            self._start_java_packaging()

    # =========================================================================
    # Python 打包
    # =========================================================================

    def _start_python_packaging(self):
        if not self.py_file_path:
            QMessageBox.warning(self, "警告", "请先选择要打包的Python文件！")
            return
        if not os.path.exists(self.py_file_path):
            QMessageBox.warning(self, "警告", "选择的Python文件不存在！")
            return
        if self.icon_path and not os.path.exists(self.icon_path):
            QMessageBox.warning(self, "警告", "选择的图标文件不存在！")
            return
        output_dir = self.output_dir
        if output_dir and not os.path.isdir(output_dir):
            QMessageBox.warning(self, "警告", "指定的输出目录不存在！")
            return

        missing = UnifiedEnvironmentChecker.get_missing_packages()
        if 'pyinstaller' in missing:
            reply = QMessageBox.question(
                self, "环境检查",
                "PyInstaller未安装，是否立即安装？",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                self.install_python_environment()
            return

        # [FIX-2] 主线程读取控件状态，线程只读快照变量
        self._pack_mode_obfuscate = self.obfuscate_radio.isChecked()
        self._pack_mode_encrypt = self.encrypt_radio.isChecked()
        self._pack_clean = self.py_clean_check.isChecked()

        # 路径快照
        self._snap_py_file = self.py_file_path
        self._snap_icon_path = self.icon_path
        self._snap_output_dir = self.output_dir

        self._set_buttons_enabled(False)
        self.open_output_btn.setEnabled(False)
        self.log_text.clear()
        self.log("=" * 50)
        self.log("开始Python打包流程...")

        thread = threading.Thread(target=self._python_packaging_thread, daemon=True)
        thread.start()

    def _python_packaging_thread(self):
        tmp_dir = None
        temp_files = []
        pack_success = False
        final_output_str = ""
        error_msg = ""

        try:
            py_file = Path(self._snap_py_file)
            original_name = py_file.stem
            source_dir = py_file.parent

            if self._snap_output_dir and os.path.isdir(self._snap_output_dir):
                output_dir = Path(self._snap_output_dir)
            else:
                output_dir = source_dir

            self.log(f"源代码目录: {source_dir}")
            self.log(f"主文件: {py_file.name}")
            self.log(f"输出目录: {output_dir}")

            # 自动检测 hidden-imports
            auto_hidden = _detect_hidden_imports(py_file)
            if auto_hidden:
                self.log(f"自动检测到 hidden-imports: {', '.join(auto_hidden)}")

            # 确定打包源文件
            if self._pack_mode_obfuscate:
                self.log(">>> 混淆模式：正在混淆源代码...")
                tmp_dir = tempfile.mkdtemp(prefix="obfuscate_")
                obfuscator = CodeObfuscator()
                source_code = py_file.read_text(encoding='utf-8')
                obfuscated = obfuscator.obfuscate(source_code)
                obfuscated_file = Path(tmp_dir) / py_file.name
                obfuscated_file.write_text(obfuscated, encoding='utf-8')
                temp_files.append(obfuscated_file)
                pack_source = obfuscated_file
                self.log("✓ 代码混淆完成")
            elif self._pack_mode_encrypt:
                self.log(">>> 加密模式：正在加密字节码...")
                tmp_dir = tempfile.mkdtemp(prefix="encrypt_")
                encrypted_file = Path(tmp_dir) / py_file.name
                BytecodeEncryptor.encrypt_file(py_file, encrypted_file)
                temp_files.append(encrypted_file)
                pack_source = encrypted_file
                self.log("✓ 字节码加密完成")
            else:
                pack_source = py_file

            # 构建 PyInstaller 命令
            cmd = self._build_pyinstaller_cmd(
                pack_source, output_dir, source_dir,
                original_name, auto_hidden
            )

            self.log(">>> 开始PyInstaller打包...")
            self._run_command(cmd, source_dir, timeout=600)

            # 检查输出
            # [BUGFIX] 由于已指定 --distpath=output_dir/dist，优先在 output_dir/dist 查找；
            # 兼容旧路径 source_dir/dist 作为兜底
            dist_dir = output_dir / "dist"
            if not dist_dir.exists():
                dist_dir = source_dir / "dist"
            if not dist_dir.exists():
                # 最后兜底：output_dir 自身
                dist_dir = output_dir

            exe_name = original_name + (".exe" if sys.platform == 'win32' else "")
            exe_path = dist_dir / exe_name

            if not exe_path.exists():
                # 搜索 dist 目录
                for f in dist_dir.iterdir():
                    if f.is_file() and original_name.lower() in f.name.lower():
                        exe_path = f
                        break

            if exe_path.exists():
                # 如果指定了输出目录，复制到 output_dir 根目录（用户期望 exe 直接在 output_dir 下）
                if self._snap_output_dir and os.path.isdir(self._snap_output_dir):
                    dest = output_dir / exe_path.name
                    # 避免源与目标相同导致 copy2 异常
                    if dest.resolve() != exe_path.resolve():
                        shutil.copy2(exe_path, dest)
                    final_output_str = str(dest)
                else:
                    final_output_str = str(exe_path)

                file_size = exe_path.stat().st_size
                size_mb = file_size / 1024 / 1024
                self.log(f"✓ 打包成功！")
                self.log(f"  输出文件: {final_output_str}")
                self.log(f"  文件大小: {size_mb:.2f} MB")
                pack_success = True
                # [BUGFIX] 「打开输出目录」应指向最终输出文件所在目录，
                # 而非中间的 dist 目录，否则用户点击后看到的不是真正的输出位置
                self._last_output_dir = str(Path(final_output_str).parent)
            else:
                error_msg = "打包完成但未找到输出文件，请检查日志"
                self.log(f"✗ {error_msg}", "ERROR")

            # 清理临时文件
            if self._pack_clean:
                self._clean_temp_files(source_dir, output_dir, temp_files)

        except Exception as e:
            error_msg = f"打包失败: {str(e)}"
            self.log(f"✗ {error_msg}", "ERROR")
        finally:
            # [FIX-6] 统一恢复按钮
            QTimer.singleShot(0, lambda: self._set_buttons_enabled(True))
            QTimer.singleShot(0, lambda: self.open_output_btn.setEnabled(True))

            if pack_success:
                QTimer.singleShot(0, lambda: QMessageBox.information(
                    self, "打包成功",
                    f"Python项目打包完成！\n\n输出文件: {final_output_str}"
                ))
            else:
                QTimer.singleShot(0, lambda: QMessageBox.warning(
                    self, "打包失败", error_msg
                ))

            # 清理临时目录
            if tmp_dir and os.path.exists(tmp_dir):
                try:
                    shutil.rmtree(tmp_dir)
                except Exception:
                    pass

    def _build_pyinstaller_cmd(self, py_file, output_dir, work_dir,
                                original_name, auto_hidden=None):
        # [BUGFIX] 重新加入 --distpath / --workpath / --specpath，
        # 这些参数在合并到 unified_bag_tool.py 时丢失了（相比 bag(python).py 的回归）。
        # 缺失会导致：
        #   1. PyInstaller 总是把产物输出到 <work_dir>/dist，忽略用户指定的 output_dir
        #   2. build/ 与 *.spec 落在 source_dir，可能与用户源码冲突
        dist_path = output_dir / 'dist'
        cmd = [
            sys.executable, "-m", "PyInstaller",
            "--noconfirm",
            "--onefile",
            f"--name={original_name}",
            f"--distpath={dist_path}",
            f"--workpath={work_dir / 'build'}",
            f"--specpath={work_dir}",
        ]

        # hidden-imports
        if auto_hidden:
            for hi in auto_hidden:
                cmd.append(f"--hidden-import={hi}")

        if self._snap_icon_path:
            cmd.append(f"--icon={self._snap_icon_path}")

        cmd.append(str(py_file))
        return cmd

    def _clean_temp_files(self, source_dir, output_dir, temp_files=None):
        self.log(">>> 清理临时文件...")
        if temp_files:
            for temp_file in temp_files:
                try:
                    if os.path.exists(temp_file):
                        os.unlink(temp_file)
                        self.log(f"已删除临时文件: {Path(temp_file).name}")
                except Exception as e:
                    self.log(f"删除临时文件失败: {e}", "WARNING")

        for dir_name in ['build', '__pycache__']:
            dir_path = source_dir / dir_name
            if dir_path.exists():
                try:
                    shutil.rmtree(dir_path)
                    self.log(f"已删除目录: {dir_name}")
                except Exception as e:
                    self.log(f"删除目录失败 {dir_name}: {e}", "WARNING")

        for spec_file in source_dir.glob("*.spec"):
            try:
                spec_file.unlink()
                self.log(f"已删除文件: {spec_file.name}")
            except Exception as e:
                self.log(f"删除文件失败 {spec_file.name}: {e}", "WARNING")

        self.log("临时文件清理完成")

    # =========================================================================
    # Go 打包
    # =========================================================================

    def _start_go_packaging(self):
        if not self.go_project_dir:
            QMessageBox.warning(self, "警告", "请先选择项目目录！")
            return

        if not UnifiedEnvironmentChecker.check_go():
            reply = QMessageBox.question(
                self, "环境检查",
                "Go环境未配置，是否现在配置？",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                self.show_environment_setup()
            return

        # [FIX-2] 主线程做路径/状态快照
        self._snap_go_project_dir = self.go_project_dir
        self._snap_go_icon_path = self.go_icon_path
        self._snap_go_output_dir = self.go_output_dir
        self._snap_go_output_name = self.go_output_name_edit.text().strip()
        self._snap_go_target_os = self.go_os_combo.currentText()
        self._snap_go_target_arch = self.go_arch_combo.currentText()
        self._snap_go_ldflags = self.go_ldflags_edit.text().strip()
        self._snap_go_cgo = self.go_cgo_check.isChecked()
        self._snap_go_race = self.go_race_check.isChecked()
        self._snap_go_trimpath = self.go_trimpath_check.isChecked()
        self._snap_go_upx = self.go_upx_check.isChecked()
        self._snap_go_upx_level = self.go_upx_level_combo.currentText()
        self._snap_go_copy_resources = self.go_copy_resources_check.isChecked()
        self._snap_go_clean = self.go_clean_check.isChecked()
        self._snap_go_tidy = self.go_tidy_check.isChecked()
        self._snap_go_main_file = self.go_main_file_edit.text().strip()

        self._set_buttons_enabled(False)
        self.log_text.clear()
        self.log("=" * 60)
        self.log("开始Go项目打包流程...")

        thread = threading.Thread(target=self._go_packaging_thread, daemon=True)
        thread.start()

    def _go_packaging_thread(self):
        pack_success = False
        final_output_str = ""
        error_msg = ""

        try:
            project_path = Path(self._snap_go_project_dir)

            # 确定输出目录
            if self._snap_go_output_dir and os.path.isdir(self._snap_go_output_dir):
                output_dir = Path(self._snap_go_output_dir)
            else:
                output_dir = project_path / "dist"

            output_dir.mkdir(parents=True, exist_ok=True)

            # 确定输出名称
            output_name = self._snap_go_output_name
            if not output_name:
                output_name = project_path.name

            # 确定目标平台
            target_os = self._snap_go_target_os
            if target_os == "当前系统":
                target_os = ""

            target_arch = self._snap_go_target_arch

            # 设置环境变量
            env = os.environ.copy()
            if target_os:
                env['GOOS'] = target_os
                env['GOARCH'] = target_arch
                self.log(f"目标平台: {target_os}/{target_arch}")

            if self._snap_go_cgo:
                env['CGO_ENABLED'] = '1'
                self.log("CGO 已启用")
            else:
                env['CGO_ENABLED'] = '0'

            # 清理
            if self._snap_go_clean:
                self.log(">>> 清理旧构建...")
                for old_file in output_dir.glob(f"{output_name}*"):
                    try:
                        old_file.unlink()
                    except Exception:
                        pass

            # go mod tidy
            if self._snap_go_tidy:
                self.log(">>> 执行 go mod tidy...")
                self._run_command(["go", "mod", "tidy"], project_path, env=env)

            # 构建命令
            cmd = ["go", "build"]

            # ldflags
            ldflags = self._snap_go_ldflags
            if ldflags:
                cmd.extend(["-ldflags", ldflags])

            # trimpath
            if self._snap_go_trimpath:
                cmd.append("-trimpath")

            # race
            if self._snap_go_race:
                cmd.append("-race")

            # 输出名称
            exe_suffix = ".exe" if (target_os == "windows" or
                                     (not target_os and sys.platform == 'win32')) else ""
            output_file = output_dir / f"{output_name}{exe_suffix}"
            cmd.extend(["-o", str(output_file)])

            # 主文件
            # [BUGFIX] 当用户未指定主文件时，应使用 "." 构建当前目录的包
            # （参考 bag(go).py 原始实现），而不是假定 "main.go" 存在。
            # 否则在没有 main.go 的项目（如多文件包、入口为其他名称）中会编译失败。
            main_file = self._snap_go_main_file or "."
            cmd.append(main_file)

            self.log(f">>> 开始编译: {' '.join(cmd)}")
            self._run_command(cmd, project_path, env=env)

            # [FIX-5] 验证输出文件
            if not output_file.exists():
                error_msg = f"编译完成但未找到输出文件: {output_file}"
                self.log(f"✗ {error_msg}", "ERROR")
            else:
                file_size = output_file.stat().st_size
                size_mb = file_size / 1024 / 1024
                self.log(f"✓ 编译成功！")
                self.log(f"  输出文件: {output_file}")
                self.log(f"  文件大小: {size_mb:.2f} MB")

                # UPX 压缩
                if self._snap_go_upx and UnifiedEnvironmentChecker.check_upx():
                    self.log(">>> 使用UPX压缩...")
                    upx_cmd = ["upx", self._snap_go_upx_level, str(output_file)]
                    try:
                        self._run_command(upx_cmd, output_dir)
                        compressed_size = output_file.stat().st_size
                        compressed_mb = compressed_size / 1024 / 1024
                        ratio = (1 - compressed_size / file_size) * 100
                        self.log(f"✓ UPX压缩完成")
                        self.log(f"  压缩后大小: {compressed_mb:.2f} MB (减少 {ratio:.1f}%)")
                    except Exception as e:
                        self.log(f"⚠ UPX压缩失败: {e}", "WARNING")

                # 复制资源文件
                if self._snap_go_copy_resources:
                    self._go_copy_resources(project_path, output_dir)

                final_output_str = str(output_file)
                pack_success = True
                self._last_output_dir = str(output_dir)

        except Exception as e:
            error_msg = f"Go打包失败: {str(e)}"
            self.log(f"✗ {error_msg}", "ERROR")
        finally:
            # [FIX-6] 统一恢复按钮
            QTimer.singleShot(0, lambda: self._set_buttons_enabled(True))
            QTimer.singleShot(0, lambda: self.open_output_btn.setEnabled(True))

            if pack_success:
                QTimer.singleShot(0, lambda: QMessageBox.information(
                    self, "打包成功",
                    f"Go项目打包完成！\n\n输出文件: {final_output_str}"
                ))
            else:
                QTimer.singleShot(0, lambda: QMessageBox.warning(
                    self, "打包失败", error_msg
                ))

    def _go_copy_resources(self, project_path, output_dir):
        """复制资源文件到输出目录"""
        self.log(">>> 复制资源文件...")
        resource_dirs = ["configs", "config", "resources", "static", "templates",
                         "public", "assets", "data", "migrations"]
        for dir_name in resource_dirs:
            src_dir = project_path / dir_name
            if src_dir.exists() and src_dir.is_dir():
                dest_dir = output_dir / dir_name
                if dest_dir.exists():
                    shutil.rmtree(dest_dir)
                shutil.copytree(src_dir, dest_dir)
                self.log(f"  复制目录: {dir_name}")

        for ext in [".yaml", ".yml", ".json", ".toml", ".ini", ".conf"]:
            for config_file in project_path.glob(f"*{ext}"):
                dest_file = output_dir / config_file.name
                shutil.copy2(config_file, dest_file)
                self.log(f"  复制文件: {config_file.name}")

    # =========================================================================
    # Java 打包  [FIX-1] 完整实现
    # =========================================================================

    def _start_java_packaging(self):
        if not self.java_project_dir:
            QMessageBox.warning(self, "警告", "请先选择项目目录！")
            return

        if not UnifiedEnvironmentChecker.check_java():
            reply = QMessageBox.question(
                self, "环境检查",
                "Java环境未配置，是否现在配置？",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                self.show_environment_setup()
            return

        # [FIX-2] 主线程做路径/状态快照
        self._snap_java_project_dir = self.java_project_dir
        self._snap_java_icon_path = self.java_icon_path
        self._snap_java_output_dir = self.java_output_dir
        self._snap_java_main_class = self.java_main_class_edit.text().strip()
        self._snap_java_project_type = self.java_project_type_combo.currentText()
        self._snap_java_pack_jar = self.java_jar_radio.isChecked()
        self._snap_java_pack_exe = self.java_exe_radio.isChecked()
        self._snap_java_include_deps = self.java_include_deps_check.isChecked()
        self._snap_java_include_resources = self.java_include_resources_check.isChecked()
        self._snap_java_clean = self.java_clean_check.isChecked()

        self._set_buttons_enabled(False)
        self.log_text.clear()
        self.log("=" * 60)
        self.log("开始Java项目打包流程...")

        thread = threading.Thread(target=self._java_packaging_thread, daemon=True)
        thread.start()

    def _java_packaging_thread(self):
        pack_success = False
        final_output_str = ""
        error_msg = ""

        try:
            project_path = Path(self._snap_java_project_dir)

            # 确定输出目录
            if self._snap_java_output_dir and os.path.isdir(self._snap_java_output_dir):
                output_dir = Path(self._snap_java_output_dir)
            else:
                output_dir = project_path / "dist"

            output_dir.mkdir(parents=True, exist_ok=True)

            project_type = self._snap_java_project_type
            self.log(f"项目类型: {project_type}")

            # 清理旧文件
            if self._snap_java_clean:
                self.log(">>> 清理旧构建...")
                if project_type == "Maven项目":
                    self._run_command(["mvn", "clean"], project_path)
                elif project_type == "Gradle项目":
                    self._run_command(["gradle", "clean"], project_path)

            # 根据项目类型执行构建
            if project_type == "Maven项目":
                self.log(">>> 使用Maven构建...")
                if not UnifiedEnvironmentChecker.check_maven():
                    raise RuntimeError("Maven未安装，请先配置环境")

                cmd = ["mvn", "package", "-DskipTests"]
                self._run_command(cmd, project_path)

                # 查找生成的 JAR
                target_dir = project_path / "target"
                jar_files = list(target_dir.glob("*.jar")) if target_dir.exists() else []
                # 排除 original-*.jar
                jar_files = [f for f in jar_files if not f.name.startswith("original-")]

                if not jar_files:
                    raise RuntimeError("Maven构建完成但未找到JAR文件")

                source_jar = jar_files[0]
                self.log(f"✓ Maven构建成功: {source_jar.name}")

            elif project_type == "Gradle项目":
                self.log(">>> 使用Gradle构建...")
                if not UnifiedEnvironmentChecker.check_gradle():
                    raise RuntimeError("Gradle未安装，请先配置环境")

                cmd = ["gradle", "jar"]
                self._run_command(cmd, project_path)

                # 查找生成的 JAR
                libs_dir = project_path / "build" / "libs"
                jar_files = list(libs_dir.glob("*.jar")) if libs_dir.exists() else []

                if not jar_files:
                    raise RuntimeError("Gradle构建完成但未找到JAR文件")

                source_jar = jar_files[0]
                self.log(f"✓ Gradle构建成功: {source_jar.name}")

            else:
                # 普通 Java 项目
                self.log(">>> 构建普通Java项目...")
                main_class = self._snap_java_main_class
                if not main_class:
                    raise RuntimeError("请指定主类（含 main 方法的全限定类名）")

                # 查找所有 .java 文件
                src_dir = project_path / "src"
                if not src_dir.exists():
                    src_dir = project_path

                java_files = list(src_dir.rglob("*.java"))
                if not java_files:
                    raise RuntimeError("未找到Java源文件")

                # 编译
                build_dir = project_path / "build"
                build_dir.mkdir(parents=True, exist_ok=True)
                classes_dir = build_dir / "classes"
                classes_dir.mkdir(parents=True, exist_ok=True)

                self.log(">>> 编译Java源文件...")
                javac_cmd = ["javac", "-d", str(classes_dir)]
                if self._snap_java_include_resources:
                    resource_dir = project_path / "src" / "main" / "resources"
                    if resource_dir.exists():
                        javac_cmd.extend(["-cp", str(resource_dir)])

                javac_cmd.extend([str(f) for f in java_files])
                self._run_command(javac_cmd, project_path)

                self.log("✓ 编译完成")

                # 打包为 JAR
                jar_name = f"{project_path.name}.jar"
                source_jar = output_dir / jar_name

                self.log(">>> 创建JAR包...")
                jar_cmd = ["jar", "cfe", str(source_jar), main_class]

                # 添加类文件
                jar_cmd.append("-C")
                jar_cmd.append(str(classes_dir))
                jar_cmd.append(".")

                # 添加资源文件
                if self._snap_java_include_resources:
                    resource_dir = project_path / "src" / "main" / "resources"
                    if resource_dir.exists():
                        jar_cmd.append("-C")
                        jar_cmd.append(str(resource_dir))
                        jar_cmd.append(".")

                self._run_command(jar_cmd, project_path)

                if not source_jar.exists():
                    raise RuntimeError("JAR创建失败")

                self.log(f"✓ JAR创建成功: {source_jar.name}")

            # 复制到输出目录
            dest_jar = output_dir / source_jar.name
            if source_jar != dest_jar:
                shutil.copy2(source_jar, dest_jar)

            final_output_str = str(dest_jar)
            file_size = dest_jar.stat().st_size
            size_mb = file_size / 1024 / 1024
            self.log(f"✓ 打包成功！")
            self.log(f"  输出文件: {final_output_str}")
            self.log(f"  文件大小: {size_mb:.2f} MB")

            # EXE 打包
            if self._snap_java_pack_exe:
                if not UnifiedEnvironmentChecker.check_launch4j():
                    self.log("⚠ Launch4j未配置，跳过EXE打包", "WARNING")
                else:
                    self.log(">>> 使用Launch4j打包EXE...")
                    exe_path = self._java_build_exe(dest_jar, output_dir)
                    if exe_path:
                        final_output_str = str(exe_path)
                        self.log(f"✓ EXE打包成功: {exe_path}")

            pack_success = True
            self._last_output_dir = str(output_dir)

        except Exception as e:
            error_msg = f"Java打包失败: {str(e)}"
            self.log(f"✗ {error_msg}", "ERROR")
        finally:
            # [FIX-6] 统一恢复按钮
            QTimer.singleShot(0, lambda: self._set_buttons_enabled(True))
            QTimer.singleShot(0, lambda: self.open_output_btn.setEnabled(True))

            if pack_success:
                QTimer.singleShot(0, lambda: QMessageBox.information(
                    self, "打包成功",
                    f"Java项目打包完成！\n\n输出文件: {final_output_str}"
                ))
            else:
                QTimer.singleShot(0, lambda: QMessageBox.warning(
                    self, "打包失败", error_msg
                ))

    def _java_build_exe(self, jar_path, output_dir):
        """使用 Launch4j 将 JAR 转换为 EXE"""
        try:
            launch4j_home = os.environ.get('LAUNCH4J_HOME', '')
            if not launch4j_home:
                return None

            if sys.platform == 'win32':
                launch4j_exe = os.path.join(launch4j_home, 'launch4j.exe')
            else:
                launch4j_exe = os.path.join(launch4j_home, 'launch4j')

            if not os.path.isfile(launch4j_exe):
                self.log(f"✗ Launch4j可执行文件不存在: {launch4j_exe}", "ERROR")
                return None

            # 生成 Launch4j 配置文件
            exe_name = jar_path.stem + ".exe"
            exe_path = output_dir / exe_name
            config_path = output_dir / "launch4j_config.xml"

            icon_path = self._snap_java_icon_path
            icon_line = f"  <icon>{icon_path}</icon>\n" if icon_path else ""

            main_class = self._snap_java_main_class
            main_class_line = f"  <mainClass>{main_class}</mainClass>\n" if main_class else ""

            config_content = f"""<?xml version="1.0" encoding="UTF-8"?>
<launch4jConfig>
  <dontWrapJar>false</dontWrapJar>
  <headerType>gui</headerType>
  <jar>{jar_path}</jar>
  <outfile>{exe_path}</outfile>
  <errTitle></errTitle>
  <cmdLine></cmdLine>
  <chdir>.</chdir>
  <priority>normal</priority>
  <downloadUrl>http://java.com/download</downloadUrl>
  <supportUrl></supportUrl>
  <stayAlive>false</stayAlive>
  <restartOnCrash>false</restartOnCrash>
  <manifest></manifest>
{icon_line}{main_class_line}
  <jre>
    <path></path>
    <bundledJre64Bit>false</bundledJre64Bit>
    <bundledJreAsFallback>false</bundledJreAsFallback>
    <minVersion>1.8</minVersion>
    <maxVersion></maxVersion>
    <jdkPreference>preferJre</jdkPreference>
    <runtimeBits>64/32</runtimeBits>
  </jre>
</launch4jConfig>
"""
            config_path.write_text(config_content, encoding='utf-8')

            # 执行 Launch4j
            cmd = [launch4j_exe, str(config_path)]
            self._run_command(cmd, output_dir)

            # 清理配置文件
            try:
                config_path.unlink()
            except Exception:
                pass

            if exe_path.exists():
                return exe_path
            else:
                self.log("✗ EXE生成失败", "ERROR")
                return None

        except Exception as e:
            self.log(f"✗ EXE打包出错: {str(e)}", "ERROR")
            return None

    # =========================================================================
    # 通用命令执行
    # =========================================================================

    def _run_command(self, cmd, work_dir, env=None, timeout=600):
        """执行命令并实时输出日志（带超时保护）"""
        self.log(f"执行命令: {' '.join(str(c) for c in cmd)}")

        process = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding='utf-8',
            errors='replace',
            env=env,
            creationflags=_CREATE_NO_WINDOW  # [FIX-3]
        )

        start_time = time.time()
        try:
            while True:
                if timeout and (time.time() - start_time) > timeout:
                    process.kill()
                    raise TimeoutError(
                        f"命令执行超时（{timeout}秒），请检查网络或磁盘状态"
                    )
                line = process.stdout.readline()
                if not line:
                    if process.poll() is not None:
                        break
                    continue
                line = line.strip()
                if line:
                    self.log(line)
        except TimeoutError:
            raise
        except Exception as e:
            self.log(f"命令执行异常: {str(e)}", "ERROR")
            raise

        if process.returncode != 0:
            raise subprocess.CalledProcessError(process.returncode, cmd)


# ===========================================================================
# 入口
# ===========================================================================

def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')

    window = UnifiedPackagerGUI()
    window.show()

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

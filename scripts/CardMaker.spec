# Apple Silicon. python -m PyInstaller scripts/CardMaker.spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH).parent
icon = str(root / "src/cardmaker/gui/assets/icon.png")
data = collect_data_files("cardmaker") + collect_data_files("genanki")
data += collect_data_files("rapidocr", includes=["*.yaml"]) + copy_metadata("huggingface_hub")
a = Analysis([str(root / "scripts/mac_entry.py")], pathex=[str(root / "src")], datas=data,
             hiddenimports=["huggingface_hub.file_download", "rapidocr.main"],
             excludes=["pytest", "tkinter", "IPython", "mlx_audio", "pymupdf.layout"])
# 应用自带版面分析；不打包 PyMuPDF 的训练资源、开发头文件和重复动态库。
a.datas = [row for row in a.datas if not row[0].startswith(("pymupdf/layout/", "pymupdf/mupdf-devel/"))]
paths = {row[0] for row in a.binaries}
a.binaries = [row for row in a.binaries
              if not row[0].startswith("onnxruntime/capi/libonnxruntime.")
              and not (row[0] == "pymupdf/libmupdf.dylib" and "libmupdf.dylib" in paths)]
exe = EXE(PYZ(a.pure), a.scripts, [], name="CardMaker", console=False, target_arch="arm64",
          exclude_binaries=True, icon=icon)
coll = COLLECT(exe, a.binaries, a.datas, name="CardMaker")
app = BUNDLE(coll, name="CardMaker.app", icon=icon, version="0.3.0",
             bundle_identifier="edu.graduation.cardmaker", info_plist={"NSHighResolutionCapable": True})

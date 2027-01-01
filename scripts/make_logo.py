"""从根目录 logo.svg 生成插件与文档图标。开发时需安装 cairosvg。"""
from pathlib import Path
import cairosvg

root = Path(__file__).resolve().parents[1]
source = (root / "logo.svg").read_bytes()
(root / "docs/logo.svg").write_bytes(source)
for filename, size in (("logo.png", 256), ("docs/logo.png", 256), ("docs/favicon.png", 64)):
    cairosvg.svg2png(bytestring=source, write_to=str(root / filename),
                    output_width=size, output_height=size)

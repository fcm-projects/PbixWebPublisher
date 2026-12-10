"""Genera los archivos de marca de PbixWebPublisher (SVG maestros y PNG derivados).

Uso:  python brand/build_brand.py [ruta-de-Montserrat[wght].ttf]

La marca es una «P» de piezas a 45° con una flecha amarilla que sale hacia arriba a la derecha
(publicar, sacar hacia afuera). Geometría en una cuadrícula de 1023 x 1454 unidades.
El logotipo usa Montserrat (licencia SIL OFL 1.1) convertida a trazos, así no depende de fuentes instaladas.
Los PNG se generan con rsvg-convert si está disponible.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

INK, AMBER, WHITE = "#0B0F1A", "#F5B400", "#FFFFFF"
MARK_W, MARK_H = 1023, 1454
MAIN = [(474, 0), (1023, 0), (1023, 574), (553, 1044), (294, 1044), (535, 803), (778, 803), (778, 244),
        (246, 244), (246, 658), (0, 904), (0, 474)]
STEM = [(246, 936), (0, 1182), (0, 1454), (246, 1208)]
ARROW_LOW = [(591, 592), (246, 937), (246, 1095), (591, 753)]   # solapa 3 u con la pieza oscura: sin línea fina
ARROW_HIGH = [(470, 431), (316, 431), (246, 501), (246, 655)]
WORDMARK = "PbixWebPublisher"
OUT = Path(__file__).resolve().parent


def points(polygon, dx=0.0, dy=0.0, scale=1.0) -> str:
    return " ".join(f"{x * scale + dx:.1f},{y * scale + dy:.1f}" for x, y in polygon)


def mark(ink: str, dx=0.0, dy=0.0, scale=1.0) -> str:
    return "".join([
        f'<polygon fill="{ink}" points="{points(MAIN, dx, dy, scale)}"/>',
        f'<polygon fill="{ink}" points="{points(STEM, dx, dy, scale)}"/>',
        f'<polygon fill="{AMBER}" points="{points(ARROW_LOW, dx, dy, scale)}"/>',
        f'<polygon fill="{AMBER}" points="{points(ARROW_HIGH, dx, dy, scale)}"/>',
    ])


def svg(width, height, body, background=None, radius=0) -> str:
    rect = f'<rect width="{width}" height="{height}" rx="{radius}" fill="{background}"/>' if background else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
            f'aria-label="PbixWebPublisher"><title>PbixWebPublisher</title>{rect}{body}</svg>\n')


def wordmarkPath(fontPath: Path, weight=500) -> tuple[str, float, float]:
    """Trazo SVG del nombre en Montserrat y su ancho y alto de mayúscula, en unidades de la fuente."""
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    font = TTFont(fontPath)
    if "fvar" in font:
        font = instantiateVariableFont(font, {"wght": weight})
    glyphSet, cmap = font.getGlyphSet(), font.getBestCmap()
    capHeight = font["OS/2"].sCapHeight
    pen, x = SVGPathPen(glyphSet), 0.0
    for char in WORDMARK:
        name = cmap[ord(char)]
        glyphSet[name].draw(TransformPen(pen, (1, 0, 0, -1, x, capHeight)))   # eje Y hacia abajo
        x += glyphSet[name].width
    return pen.getCommands(), x, capHeight


def lockup(ink: str, fontPath: Path) -> str:
    path, textWidth, capHeight = wordmarkPath(fontPath)
    markHeight = 1000.0
    scale = markHeight / MARK_H
    markWidth = MARK_W * scale
    textScale = (markHeight * 0.42) / capHeight          # mayúsculas al 42 % de la altura de la marca
    gap = markHeight * 0.22
    textX, textY = markWidth + gap, (markHeight - capHeight * textScale) / 2
    width = textX + textWidth * textScale
    body = mark(ink, 0, 0, scale) + (f'<path fill="{ink}" transform="translate({textX:.1f} {textY:.1f}) '
                                     f'scale({textScale:.4f})" d="{path}"/>')
    return svg(width, markHeight, body)


def main() -> None:
    files = {
        "pwp-mark.svg": svg(MARK_W, MARK_H, mark(INK)),
        "pwp-mark-inverse.svg": svg(MARK_W, MARK_H, mark(WHITE)),
    }
    size, inner = 1600, 1100
    scale = inner / MARK_H
    dx, dy = (size - MARK_W * scale) / 2, (size - MARK_H * scale) / 2
    files["pwp-icon-dark.svg"] = svg(size, size, mark(WHITE, dx, dy, scale), background=INK, radius=320)
    files["pwp-icon-light.svg"] = svg(size, size, mark(INK, dx, dy, scale), background=WHITE, radius=320)
    fontPath = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/usr/share/fonts/truetype/google-fonts/ofl/montserrat/Montserrat[wght].ttf")
    if fontPath.exists():
        files["pwp-lockup.svg"] = lockup(INK, fontPath)
        files["pwp-lockup-inverse.svg"] = lockup(WHITE, fontPath)
    for name, content in files.items():
        (OUT / name).write_text(content, encoding="utf-8")
    renderer = shutil.which("rsvg-convert")
    if renderer:
        png = OUT / "png"
        png.mkdir(exist_ok=True)
        for name, widths in {"pwp-icon-dark": (512, 180, 64, 32), "pwp-icon-light": (512,), "pwp-mark": (512,),
                             "pwp-mark-inverse": (512,), "pwp-lockup": (1600,), "pwp-lockup-inverse": (1600,)}.items():
            if (OUT / f"{name}.svg").exists():
                for width in widths:
                    subprocess.run([renderer, "-w", str(width), str(OUT / f"{name}.svg"), "-o", str(png / f"{name}-{width}.png")],
                                   check=True)
    print("Archivos de marca generados en", OUT)


if __name__ == "__main__":
    main()

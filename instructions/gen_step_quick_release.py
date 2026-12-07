"""Лист пиктограммной инструкции: установка вертикального быстросъёмного шара ТСУ.
Стиль — как в технических инструкциях на ТСУ: тонкий контур кузова, детали в сером 3D,
выноски-увеличения, позиции в чёрных плашках, номер шага в рамке.
Выход: step_quick_release.svg (A4 landscape, 1123x794 px)."""
import math, os

K = "#111"
TOP, FRONT, SIDE, DARK, LIGHT = "#cfcfcf", "#a2a2a2", "#767676", "#4d4d4d", "#e4e4e4"
FONT = "font-family='Verdana, DejaVu Sans, Arial, sans-serif' font-weight='bold'"
o = []
a = o.append


def ell_pts(cx, cy, rx, ry, a0, a1, n=40):
    return [(cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + ry * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def arrow_head(x0, y0, x1, y1, size=20):
    ang = math.atan2(y1 - y0, x1 - x0)
    p = lambda r, t: (x1 + r * math.cos(ang + t), y1 + r * math.sin(ang + t))
    (ax, ay), (bx, by) = p(size, math.pi * 0.83), p(size, -math.pi * 0.83)
    a(f"<polygon points='{x1:.1f},{y1:.1f} {ax:.1f},{ay:.1f} {bx:.1f},{by:.1f}' fill='{K}'/>")


def rot_arrow(cx, cy, rx, ry, a0, a1, w=6):
    """Пунктирная стрелка вращения (по эллипсу)."""
    pts = ell_pts(cx, cy, rx, ry, a0, a1)
    d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts[:-3])
    a(f"<path d='{d}' fill='none' stroke='{K}' stroke-width='{w}' stroke-dasharray='9 5'/>")
    (x0, y0), (x1, y1) = pts[-4], pts[-1]
    arrow_head(x0, y0, x1 + (x1 - x0) * 0.6, y1 + (y1 - y0) * 0.6, size=w * 3.2)


def move_arrow(x0, y0, x1, y1, w=7):
    """Толстая пунктирная стрелка перемещения."""
    L = math.hypot(x1 - x0, y1 - y0); ux, uy = (x1 - x0) / L, (y1 - y0) / L
    ex, ey = x1 - ux * w * 2.6, y1 - uy * w * 2.6
    a(f"<line x1='{x0}' y1='{y0}' x2='{ex:.1f}' y2='{ey:.1f}' stroke='{K}' stroke-width='{w}' stroke-dasharray='12 6'/>")
    arrow_head(ex, ey, x1, y1, size=w * 3.4)


def label(x, y, t):
    w = 16 + 15 * len(t)
    a(f"<rect x='{x}' y='{y}' width='{w}' height='30' fill='{K}'/>")
    a(f"<text x='{x + w / 2}' y='{y + 23}' text-anchor='middle' font-size='21' fill='white' {FONT}>{t}</text>")
    return w


def leader(x0, y0, x1, y1, w=1.6):
    a(f"<line x1='{x0}' y1='{y0}' x2='{x1}' y2='{y1}' stroke='{K}' stroke-width='{w}'/>")


def box(x, y, w, h, d, sw=2):
    """Параллелепипед: лицевая грань + верх + правая грань (косоугольная проекция)."""
    dx, dy = d * 0.75, -d * 0.55
    a(f"<polygon points='{x},{y} {x+dx},{y+dy} {x+w+dx},{y+dy} {x+w},{y}' fill='{TOP}' stroke='{K}' stroke-width='{sw}' stroke-linejoin='round'/>")
    a(f"<polygon points='{x+w},{y} {x+w+dx},{y+dy} {x+w+dx},{y+h+dy} {x+w},{y+h}' fill='{SIDE}' stroke='{K}' stroke-width='{sw}' stroke-linejoin='round'/>")
    a(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' fill='{FRONT}' stroke='{K}' stroke-width='{sw}'/>")


def tube(d, w):
    """Изогнутая труба (шея шара) с объёмной заливкой."""
    a(f"<path d='{d}' fill='none' stroke='{K}' stroke-width='{w}'/>")
    a(f"<path d='{d}' fill='none' stroke='{SIDE}' stroke-width='{w-5}'/>")
    a(f"<path d='{d}' fill='none' stroke='{FRONT}' stroke-width='{w*0.55:.1f}' transform='translate(-3,-2)'/>")
    a(f"<path d='{d}' fill='none' stroke='{LIGHT}' stroke-width='{w*0.14:.1f}' transform='translate(-7,-5)'/>")


def ball(cx, cy, r):
    a(f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='url(#ballg)' stroke='{K}' stroke-width='2.5'/>")


def handwheel(cx, cy, rx, ry, length, face=True, keyhole=True):
    """Маховик-цилиндр, ось горизонтальна, торец смотрит влево (к зрителю)."""
    bx = cx + length
    a(f"<ellipse cx='{bx}' cy='{cy}' rx='{rx}' ry='{ry}' fill='{SIDE}' stroke='{K}' stroke-width='2'/>")
    a(f"<rect x='{cx}' y='{cy-ry}' width='{length}' height='{2*ry}' fill='{FRONT}'/>")
    for i in range(1, 16):
        t = -math.pi / 2 + math.pi * i / 16
        yy = cy + ry * math.sin(t)
        shade = DARK if abs(math.sin(t)) > 0.75 else SIDE
        a(f"<line x1='{cx - rx*math.cos(t):.1f}' y1='{yy:.1f}' x2='{bx:.1f}' y2='{yy:.1f}' stroke='{shade}' stroke-width='{max(1, ry/40):.1f}'/>")
    a(f"<line x1='{cx}' y1='{cy-ry}' x2='{bx}' y2='{cy-ry}' stroke='{K}' stroke-width='2'/>")
    a(f"<line x1='{cx}' y1='{cy+ry}' x2='{bx}' y2='{cy+ry}' stroke='{K}' stroke-width='2'/>")
    a(f"<ellipse cx='{cx}' cy='{cy}' rx='{rx}' ry='{ry}' fill='{TOP}' stroke='{K}' stroke-width='2.2'/>")
    if face:
        a(f"<ellipse cx='{cx}' cy='{cy}' rx='{rx*0.72:.1f}' ry='{ry*0.72:.1f}' fill='{LIGHT}' stroke='{K}' stroke-width='1.6'/>")
    if keyhole:
        a(f"<ellipse cx='{cx}' cy='{cy}' rx='{rx*0.26:.1f}' ry='{ry*0.24:.1f}' fill='{FRONT}' stroke='{K}' stroke-width='1.8'/>")
        a(f"<rect x='{cx - rx*0.05:.1f}' y='{cy - ry*0.15:.1f}' width='{rx*0.1:.1f}' height='{ry*0.3:.1f}' fill='{K}'/>")


def key_side(cx, cy, s=1.0, rot=0):
    """Ключ, вид сбоку: головка + жало (жало направлено вправо, в замок)."""
    a(f"<g transform='translate({cx},{cy}) rotate({rot}) scale({s})'>")
    a(f"<path d='M0,-4 H34 V-1 H38 V3 H34 V5 H0 Z' fill='{LIGHT}' stroke='{K}' stroke-width='2' stroke-linejoin='round'/>")
    a(f"<path d='M-52,-16 Q-56,0 -52,16 L-6,12 Q0,0 -6,-12 Z' fill='{TOP}' stroke='{K}' stroke-width='2.2' stroke-linejoin='round'/>")
    a(f"<circle cx='-40' cy='0' r='5' fill='white' stroke='{K}' stroke-width='2'/>")
    a(f"<path d='M-50,-10 Q-52,0 -50,10' fill='none' stroke='{LIGHT}' stroke-width='2'/>")
    a("</g>")


def ball_mount(x, y, s=1.0, mirror=True, pin=True):
    """Вертикальный быстросъёмный шар (поз. 5). Начало = верх штыря.
    mirror=True: шар справа, маховик слева. Возвращает центр торца маховика."""
    sx = -s if mirror else s
    a(f"<g transform='translate({x},{y}) scale({sx},{s})'>")
    tube("M-5,140 C-10,235 -135,240 -140,62", 40)
    a(f"<rect x='-156' y='50' width='32' height='18' fill='{FRONT}' stroke='{K}' stroke-width='2.5'/>")
    a(f"<rect x='-152' y='36' width='24' height='16' fill='{SIDE}' stroke='{K}' stroke-width='2'/>")
    a("</g>")
    ball(x + sx * -140, y + 18 * s, 32 * s)  # без зеркала, чтобы блик был сверху-слева
    if pin:
        box(x - 12 * s, y, 24 * s, 92 * s, 12 * s)
        for yy in (24, 44):
            a(f"<circle cx='{x}' cy='{y + yy * s}' r='{4.5 * s}' fill='{DARK}' stroke='{K}' stroke-width='1.5'/>")
    box(x - 30 * s, y + 88 * s, 60 * s, 64 * s, 14 * s)
    a(f"<circle cx='{x + 14 * s}' cy='{y + 104 * s}' r='{5 * s}' fill='{SIDE}' stroke='{K}' stroke-width='1.5'/>")
    if mirror:
        cx = x - 59 * s
        handwheel(cx, y + 118 * s, 10 * s, 34 * s, 18 * s)
    else:
        cx = x + 41 * s
        handwheel(cx, y + 118 * s, 10 * s, 34 * s, 18 * s)
    return cx, y + 118 * s


def receiver(x, y, s=1.0):
    """Приёмный корпус с кронштейном. Начало = низ гнезда (центр)."""
    a(f"<g transform='translate({x},{y}) scale({s})'>")
    a(f"<polygon points='-62,-96 58,-104 70,-112 70,-62 58,-54 -62,-46' fill='{FRONT}' stroke='{K}' stroke-width='2' stroke-linejoin='round'/>")
    a(f"<polygon points='58,-104 70,-112 70,-62 58,-54' fill='{SIDE}' stroke='{K}' stroke-width='2' stroke-linejoin='round'/>")
    for hx, hy in ((-48, -72), (44, -78)):
        a(f"<ellipse cx='{hx}' cy='{hy}' rx='7' ry='8' fill='{DARK}' stroke='{K}' stroke-width='1.5'/>")
        a(f"<ellipse cx='{hx}' cy='{hy}' rx='3' ry='3.5' fill='{LIGHT}'/>")
    a("</g>")
    box(x - 22 * s, y - 86 * s, 44 * s, 86 * s, 18 * s)
    a(f"<g transform='translate({x},{y}) scale({s})'>")
    a(f"<circle cx='4' cy='-58' r='6' fill='{SIDE}' stroke='{K}' stroke-width='1.5'/>")
    a(f"<polygon points='-12,0 12,0 18,-4 -6,-4' fill='{K}'/>")
    a("</g>")


# ================= лист =================
a("<svg xmlns='http://www.w3.org/2000/svg' width='1123' height='794' viewBox='0 0 1123 794'>")
a("<defs>")
a("<radialGradient id='ballg' cx='0.35' cy='0.3' r='0.75'><stop offset='0' stop-color='#ffffff'/>"
  "<stop offset='0.35' stop-color='#d0d0d0'/><stop offset='1' stop-color='#5a5a5a'/></radialGradient>")
a("<clipPath id='main'><rect x='20' y='20' width='1083' height='754'/></clipPath>")
a("<clipPath id='insL'><rect x='42' y='372' width='356' height='306'/></clipPath>")
a("<clipPath id='insR'><rect x='787' y='357' width='294' height='321'/></clipPath>")
a("</defs>")
a("<rect width='1123' height='794' fill='white'/>")

# ---------- кузов (тонкий контур) ----------
a("<g clip-path='url(#main)' fill='none' stroke='#111' stroke-width='1.6' stroke-linejoin='round'>")
a("<path d='M300,20 C380,118 740,118 820,20' fill='white'/>")
a("<path d='M330,20 C400,96 720,96 790,20'/>")
a("<path d='M395,20 C450,66 670,66 725,20'/>")
for i in range(12):
    t = (i + 0.5) / 12
    xx = 330 + 460 * t
    yy = 20 + 76 * 4 * t * (1 - t)
    a(f"<line x1='{xx:.0f}' y1='{yy:.0f}' x2='{xx+6:.0f}' y2='{yy+14:.0f}'/>")
a("<path d='M20,170 C260,150 700,128 1103,112 L1103,148 C700,160 260,182 20,206 Z' fill='white'/>")
a("<path d='M20,188 C260,166 700,144 1103,130'/>")
a("<path d='M470,140 C620,136 820,128 960,122 L975,134 C830,140 630,148 480,152 Z'/>")
for i in range(7):
    xx = 500 + i * 62
    a(f"<path d='M{xx},{146 - i*2.6:.0f} l26,-1.2'/>")
a("<path d='M20,206 C260,182 700,160 1103,148 L1103,262 C700,270 260,292 20,318 Z' fill='white'/>")
a("<path d='M80,214 L320,200 L322,282 L84,300 Z'/>")
a("<path d='M92,222 L310,209 L312,274 L96,290 Z'/>")
a("<path d='M340,198 L340,284 M540,186 L542,276 M760,176 L762,268'/>")
a("<ellipse cx='450' cy='238' rx='7' ry='6'/><ellipse cx='680' cy='225' rx='7' ry='6'/><ellipse cx='900' cy='214' rx='7' ry='6'/>")
a("<path d='M20,318 C260,292 700,270 1103,262 L1103,284 C700,292 260,314 20,340 Z' fill='white'/>")
a("<path d='M40,329 C260,306 700,284 1100,275' stroke-width='1'/>")
a("</g>")

# ---------- приёмник и быстросъём ----------
receiver(600, 405)
MX, MY = 596, 470
for dx in (-12, 12):
    leader(MX + dx, MY - 8, 600 + dx * 0.9, 410, 1.2)
wx, wy = ball_mount(MX, MY, 1.0, mirror=True)
move_arrow(650, 545, 650, 412, w=7)
label(770, 690, "5")
leader(770, 705, 728, 676)

# ---------- выноска слева: взвод механизма ключом и маховиком ----------
a(f"<circle cx='{wx}' cy='{wy}' r='30' fill='none' stroke='{K}' stroke-width='1.6'/>")
leader(wx - 21, wy - 21, 400, 370)
leader(wx - 21, wy + 21, 400, 680)
a("<rect x='40' y='370' width='360' height='310' fill='white' stroke='#111' stroke-width='2.5'/>")
a("<g clip-path='url(#insL)'>")
box(266, 330, 42, 140, 22)
a(f"<circle cx='287' cy='400' r='7' fill='{DARK}' stroke='{K}' stroke-width='1.5'/>")
a(f"<circle cx='287' cy='432' r='7' fill='{DARK}' stroke='{K}' stroke-width='1.5'/>")
tube("M320,585 C330,660 380,690 420,690", 70)
box(232, 470, 120, 120, 34)
handwheel(176, 530, 40, 86, 56)
key_side(176, 530, 1.4, rot=0)
rot_arrow(176, 530, 40, 74, 205, 300, w=5)
rot_arrow(176, 530, 95, 135, 115, 245, w=7)
a("</g>")

# ---------- выноска справа: запереть ключом, вынуть ключ ----------
a(f"<circle cx='604' cy='395' r='24' fill='none' stroke='{K}' stroke-width='1.6'/>")
leader(626, 386, 785, 355)
leader(626, 404, 785, 470)
a("<rect x='785' y='355' width='298' height='325' fill='white' stroke='#111' stroke-width='2.5'/>")
a("<g clip-path='url(#insR)'>")
a(f"<polygon points='930,330 1080,320 1095,310 1095,390 1080,400 930,410' fill='{FRONT}' stroke='{K}' stroke-width='2'/>")
box(975, 340, 66, 120, 26)
tube("M1040,568 C1050,640 1090,670 1120,670", 64)
box(950, 462, 118, 110, 30)
a(f"<line x1='950' y1='462' x2='1068' y2='462' stroke='{K}' stroke-width='3.5'/>")
handwheel(898, 517, 34, 74, 52)
rot_arrow(898, 517, 30, 58, 330, 215, w=5)
key_side(872, 648, 1.0, rot=0)
move_arrow(888, 592, 866, 628, w=5)
a("</g>")

# ---------- рамка шага и номер ----------
a("<rect x='20' y='20' width='1083' height='754' fill='none' stroke='#111' stroke-width='3'/>")
a("<rect x='20' y='700' width='74' height='74' fill='white' stroke='#111' stroke-width='3'/>")
a(f"<text x='57' y='752' text-anchor='middle' font-size='44' fill='{K}' {FONT}>N</text>")
a("</svg>")

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "step_quick_release.svg")
open(out, "w", encoding="utf-8").write("\n".join(o))
print(out)

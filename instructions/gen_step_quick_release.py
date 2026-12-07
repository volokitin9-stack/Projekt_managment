"""Генератор листа пиктограммной инструкции: установка вертикального быстросъёмного шара ТСУ.
Выход: step_quick_release.svg (A4 landscape, 1123x794 px)."""
import math, os

K = "#111"
RED = "#d62828"
GRN = "#2a9d3a"
G1, G2, G3 = "#f2f2f2", "#e2e2e2", "#c8c8c8"
FONT = "font-family='Verdana, DejaVu Sans, Arial, sans-serif' font-weight='bold'"

o = []
a = o.append


def arc(cx, cy, r, a0, a1, w=5, color=K, end=True, start=False):
    """Дуга со стрелкой; углы в градусах, 0 = вправо, по часовой (ось y вниз)."""
    p = lambda t: (cx + r * math.cos(math.radians(t)), cy + r * math.sin(math.radians(t)))
    x0, y0 = p(a0); x1, y1 = p(a1)
    large = 1 if abs(a1 - a0) > 180 else 0
    sweep = 1 if a1 > a0 else 0
    me = " marker-end='url(#ah)'" if end else ""
    ms = " marker-start='url(#ah)'" if start else ""
    a(f"<path d='M{x0:.1f},{y0:.1f} A{r},{r} 0 {large} {sweep} {x1:.1f},{y1:.1f}' fill='none' stroke='{color}' stroke-width='{w}'{me}{ms}/>")


def line_arrow(x0, y0, x1, y1, w=5, dash=None):
    d = f" stroke-dasharray='{dash}'" if dash else ""
    a(f"<line x1='{x0}' y1='{y0}' x2='{x1}' y2='{y1}' stroke='{K}' stroke-width='{w}'{d} marker-end='url(#ah)'/>")


def frame(x, y, w, h):
    a(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' fill='white' stroke='{K}' stroke-width='3'/>")


def badge_num(x, y, t, size=34):
    a(f"<rect x='{x}' y='{y}' width='{size}' height='{size}' fill='{K}'/>")
    a(f"<text x='{x+size/2}' y='{y+size*0.74}' text-anchor='middle' font-size='{size*0.68}' fill='white' {FONT}>{t}</text>")


def circ_num(x, y, t):
    a(f"<circle cx='{x}' cy='{y}' r='15' fill='white' stroke='{K}' stroke-width='3'/>")
    a(f"<text x='{x}' y='{y+7}' text-anchor='middle' font-size='19' fill='{K}' {FONT}>{t}</text>")


def ok(cx, cy, r=18):
    a(f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='{GRN}'/>")
    s = r / 18
    a(f"<polyline points='{cx-8*s},{cy} {cx-2*s},{cy+7*s} {cx+9*s},{cy-7*s}' fill='none' stroke='white' stroke-width='{5*s}' stroke-linecap='round' stroke-linejoin='round'/>")


def bad(cx, cy, r=18):
    a(f"<circle cx='{cx}' cy='{cy}' r='{r}' fill='{RED}'/>")
    s = r / 18
    a(f"<path d='M{cx-7*s},{cy-7*s} L{cx+7*s},{cy+7*s} M{cx+7*s},{cy-7*s} L{cx-7*s},{cy+7*s}' stroke='white' stroke-width='{5*s}' stroke-linecap='round'/>")


def padlock(x, y, closed=True, s=1.0):
    a(f"<g transform='translate({x},{y}) scale({s})'>")
    if closed:
        a(f"<path d='M-10,-2 V-14 A10,10 0 0 1 10,-14 V-2' fill='none' stroke='{K}' stroke-width='5'/>")
    else:
        a(f"<path d='M10,-2 V-20 A10,10 0 0 0 -10,-20 V-14' fill='none' stroke='{K}' stroke-width='5'/>")
    a(f"<rect x='-16' y='-4' width='32' height='26' rx='4' fill='{K}'/>")
    a(f"<circle cx='0' cy='7' r='4' fill='white'/><rect x='-1.5' y='8' width='3' height='8' fill='white'/>")
    a("</g>")


def wheel_face(cx, cy, r=62, ind=None, key=False):
    """Маховик быстросъёма, вид в лоб. ind = цвет индикатора."""
    s = r / 62
    a(f"<g transform='translate({cx},{cy}) scale({s})'>")
    a(f"<circle r='62' fill='white' stroke='{K}' stroke-width='3'/>")
    for i in range(28):
        t = math.radians(i * 360 / 28)
        a(f"<line x1='{55*math.cos(t):.1f}' y1='{55*math.sin(t):.1f}' x2='{62*math.cos(t):.1f}' y2='{62*math.sin(t):.1f}' stroke='{K}' stroke-width='2'/>")
    a(f"<circle r='46' fill='{G1}' stroke='{K}' stroke-width='2'/>")
    a(f"<circle r='15' fill='{G3}' stroke='{K}' stroke-width='2.5'/>")
    a(f"<rect x='-2.5' y='-10' width='5' height='20' fill='{K}'/>")
    if ind:
        a(f"<rect x='-11' y='-41' width='22' height='15' rx='3' fill='{ind}' stroke='{K}' stroke-width='2.5'/>")
    if key:
        a(f"<rect x='-11' y='-6' width='22' height='54' rx='9' fill='white' stroke='{K}' stroke-width='2.5' transform='rotate(180)'/>")
        a(f"<circle cx='0' cy='-34' r='5' fill='white' stroke='{K}' stroke-width='2.5'/>")
    a("</g>")


def key_icon(x, y, s=1.0, rot=0):
    a(f"<g transform='translate({x},{y}) rotate({rot}) scale({s})'>")
    a(f"<circle cx='0' cy='-28' r='15' fill='white' stroke='{K}' stroke-width='3'/>")
    a(f"<circle cx='0' cy='-30' r='5' fill='white' stroke='{K}' stroke-width='2.5'/>")
    a(f"<path d='M-5,-14 V30 H5 V24 H10 V18 H5 V12 H10 V6 H5 V-14' fill='white' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
    a("</g>")


def ball_mount(x, y, s, ind=RED, pin=True):
    """Вертикальный быстросъёмный шар (поз. 5), вид сбоку. Начало = верх штыря."""
    a(f"<g transform='translate({x},{y}) scale({s})'>")
    neck = "M-5,140 C-10,235 -135,240 -140,62"
    a(f"<path d='{neck}' fill='none' stroke='{K}' stroke-width='42'/>")
    a(f"<path d='{neck}' fill='none' stroke='white' stroke-width='35'/>")
    a(f"<path d='{neck}' fill='none' stroke='{G2}' stroke-width='12' transform='translate(5,4)'/>")
    a(f"<rect x='-156' y='52' width='32' height='16' rx='2' fill='white' stroke='{K}' stroke-width='3.5'/>")
    a(f"<circle cx='-140' cy='22' r='33' fill='white' stroke='{K}' stroke-width='3.5'/>")
    a(f"<path d='M-160,8 A22,22 0 0 1 -146,-4' fill='none' stroke='{G3}' stroke-width='5' stroke-linecap='round'/>")
    if pin:
        a(f"<polygon points='12,0 21,-7 21,85 12,92' fill='{G3}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
        a(f"<polygon points='-12,0 -3,-7 21,-7 12,0' fill='{G1}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
        a(f"<rect x='-12' y='0' width='24' height='92' fill='white' stroke='{K}' stroke-width='3'/>")
        for yy in (24, 44):
            a(f"<circle cx='0' cy='{yy}' r='4.5' fill='{G3}' stroke='{K}' stroke-width='2'/>")
    a(f"<polygon points='30,88 41,80 41,144 30,152' fill='{G3}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
    a(f"<polygon points='-30,88 -19,80 41,80 30,88' fill='{G1}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
    a(f"<rect x='-30' y='88' width='60' height='64' rx='4' fill='white' stroke='{K}' stroke-width='3'/>")
    a(f"<rect x='-21' y='110' width='18' height='14' rx='3' fill='{ind}' stroke='{K}' stroke-width='2.5'/>")
    # маховик (вид с ребра)
    a(f"<ellipse cx='45' cy='118' rx='10' ry='34' fill='{G2}' stroke='{K}' stroke-width='3'/>")
    a(f"<rect x='45' y='84' width='14' height='68' fill='{G2}' stroke='none'/>")
    for yy in range(90, 150, 8):
        a(f"<line x1='46' y1='{yy}' x2='58' y2='{yy}' stroke='{K}' stroke-width='1.5'/>")
    a(f"<line x1='45' y1='84' x2='59' y2='84' stroke='{K}' stroke-width='3'/><line x1='45' y1='152' x2='59' y2='152' stroke='{K}' stroke-width='3'/>")
    a(f"<ellipse cx='59' cy='118' rx='10' ry='34' fill='white' stroke='{K}' stroke-width='3'/>")
    a(f"<ellipse cx='60' cy='118' rx='4' ry='10' fill='{G3}' stroke='{K}' stroke-width='2'/>")
    a("</g>")


def receiver(x, y, s=1.0):
    """Приёмный корпус (на раме под бампером). Начало = низ гнезда."""
    a(f"<g transform='translate({x},{y}) scale({s})'>")
    a(f"<polygon points='-38,-72 38,-76 38,-50 -38,-46' fill='{G2}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
    a(f"<polygon points='24,-82 36,-90 36,-8 24,0' fill='{G3}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
    a(f"<rect x='-24' y='-82' width='48' height='82' fill='white' stroke='{K}' stroke-width='3'/>")
    a(f"<circle cx='-12' cy='-62' r='5' fill='{G3}' stroke='{K}' stroke-width='2'/><circle cx='12' cy='-62' r='5' fill='{G3}' stroke='{K}' stroke-width='2'/>")
    a(f"<ellipse cx='4' cy='0' rx='16' ry='5' fill='{K}'/>")
    a("</g>")


# ---------- лист ----------
a("<svg xmlns='http://www.w3.org/2000/svg' width='1123' height='794' viewBox='0 0 1123 794'>")
a(f"<defs><marker id='ah' viewBox='0 0 10 10' refX='4' refY='5' markerWidth='4' markerHeight='4' orient='auto-start-reverse'><path d='M0,0 L10,5 L0,10 z' fill='{K}'/></marker></defs>")
a("<rect width='1123' height='794' fill='white'/>")

# ===== ГЛАВНЫЙ ВИД =====
frame(30, 30, 620, 570)
# запаска
a(f"<path d='M215,48 Q365,128 515,48' fill='{G2}' stroke='{K}' stroke-width='3'/>")
for i in range(9):
    xx = 240 + i * 31
    yy = 48 + 80 * (1 - ((xx - 365) / 150) ** 2) * 0.75
    a(f"<line x1='{xx}' y1='{yy-14:.0f}' x2='{xx+8}' y2='{yy-2:.0f}' stroke='{K}' stroke-width='2'/>")
# бампер
a(f"<polygon points='45,128 82,100 600,84 628,106' fill='{G1}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
a(f"<polygon points='45,128 628,106 628,236 45,256' fill='white' stroke='{K}' stroke-width='3.5' stroke-linejoin='round'/>")
a(f"<polygon points='45,256 628,236 608,268 66,288' fill='{G2}' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
a(f"<polygon points='88,146 262,140 262,212 88,219' fill='white' stroke='{K}' stroke-width='3'/>")
a(f"<polygon points='98,154 252,149 252,203 98,209' fill='none' stroke='{K}' stroke-width='1.5'/>")
for xx in (300, 445):
    a(f"<line x1='{xx}' y1='{136 - (xx-45)*22/583:.0f}' x2='{xx}' y2='{250 - (xx-45)*20/583:.0f}' stroke='{K}' stroke-width='2'/>")
a(f"<circle cx='330' cy='185' r='7' fill='{G3}' stroke='{K}' stroke-width='2'/><circle cx='560' cy='177' r='7' fill='{G3}' stroke='{K}' stroke-width='2'/>")
# приёмник
receiver(400, 345)
# быстросъём + направляющие
MX, MY, MS = 396, 400, 0.85
for dx in (-10, 10):
    a(f"<line x1='{MX+dx}' y1='{MY-6}' x2='{MX+dx+4}' y2='350' stroke='{K}' stroke-width='1.5' stroke-dasharray='5 4'/>")
ball_mount(MX, MY, MS, ind=RED)
line_arrow(345, 470, 345, 365, w=6, dash="14 8")
# КЛИК
for ang in (-35, 0, 35):
    t = math.radians(ang)
    a(f"<line x1='{448+14*math.cos(t):.0f}' y1='{330+14*math.sin(t):.0f}' x2='{448+30*math.cos(t):.0f}' y2='{330+30*math.sin(t):.0f}' stroke='{K}' stroke-width='3.5' stroke-linecap='round'/>")
a(f"<text x='486' y='339' font-size='24' fill='{K}' {FONT}>КЛИК!</text>")
# позиция 5
badge_num(170, 530, "5")
a(f"<line x1='204' y1='547' x2='318' y2='555' stroke='{K}' stroke-width='2'/>")
# выноска на маховик
WX, WY = MX + 59 * MS, MY + 118 * MS
a(f"<circle cx='{WX}' cy='{WY}' r='38' fill='none' stroke='{K}' stroke-width='2'/>")
a(f"<line x1='{WX+27}' y1='{WY-27}' x2='665' y2='60' stroke='{K}' stroke-width='2'/>")
a(f"<line x1='{WX+38}' y1='{WY}' x2='665' y2='285' stroke='{K}' stroke-width='2'/>")
# номер шага
a(f"<rect x='30' y='545' width='60' height='55' fill='white' stroke='{K}' stroke-width='3'/>")
a(f"<text x='60' y='586' text-anchor='middle' font-size='34' fill='{K}' {FONT}>N</text>")

# ===== А. Взвод механизма до установки =====
frame(665, 30, 428, 255)
circ_num(690, 55, "1")
wheel_face(775, 165, 62, ind=None, key=True)
arc(775, 165, 82, -150, -95, w=5)
padlock(840, 70, closed=False, s=0.9)
line_arrow(858, 165, 892, 165, w=5)
circ_num(915, 55, "2")
wheel_face(1000, 165, 62, ind=RED)
arc(1000, 165, 80, 200, 330, w=6)
arc(1000, 165, 80, 30, 150, w=6)

# ===== B. Проверка после установки =====
frame(665, 300, 428, 300)
circ_num(690, 325, "3")
wheel_face(755, 450, 54, ind=GRN)
ok(755, 545, 20)
# мини-сцена: шар вставлен до упора, люфта нет
a(f"<line x1='900' y1='385' x2='1080' y2='385' stroke='{K}' stroke-width='3'/>")
receiver(1010, 470, 0.85)
ball_mount(1006, 402, 0.85, ind=GRN, pin=False)
a(f"<line x1='1062' y1='548' x2='1036' y2='475' stroke='{K}' stroke-width='2'/>")
a(f"<text x='1062' y='568' text-anchor='middle' font-size='17' fill='{K}' {FONT}>0 мм</text>")
# тест рывком — не выходит
a(f"<line x1='845' y1='395' x2='845' y2='470' stroke='{K}' stroke-width='5' marker-start='url(#ah)' marker-end='url(#ah)'/>")
ok(845, 510, 18)

# ===== Нижний ряд =====
# C. Запереть ключом и вынуть ключ
frame(30, 615, 360, 150)
circ_num(55, 640, "4")
wheel_face(120, 698, 48, ind=GRN, key=True)
arc(120, 698, 62, -40, -95, w=4.5)
padlock(205, 698, closed=True)
line_arrow(232, 698, 262, 698, w=5)
key_icon(320, 712, 0.85, rot=0)
line_arrow(320, 660, 320, 630, w=4.5)
# D. Индикатор: красный — нельзя ехать, зелёный — можно
frame(405, 615, 330, 150)
wheel_face(490, 690, 48, ind=RED)
bad(540, 740, 17)
wheel_face(650, 690, 48, ind=GRN)
ok(700, 740, 17)
# E. Не держать пальцы в зазоре маховика
frame(750, 615, 343, 150)
a(f"<rect x='800' y='640' width='70' height='100' rx='4' fill='white' stroke='{K}' stroke-width='3'/>")
a(f"<rect x='878' y='640' width='18' height='100' rx='4' fill='{G2}' stroke='{K}' stroke-width='3'/>")
line_arrow(915, 690, 899, 690, w=5)
a(f"<path d='M1010,672 H884 A18,18 0 0 0 884,708 H1010' fill='#f6d7c3' stroke='{K}' stroke-width='3'/>")
a(f"<path d='M892,676 A12,12 0 0 0 892,704 H904 V676 Z' fill='white' stroke='{K}' stroke-width='2'/>")
a(f"<circle cx='905' cy='690' r='58' fill='none' stroke='{RED}' stroke-width='8'/>")
a(f"<line x1='864' y1='649' x2='946' y2='731' stroke='{RED}' stroke-width='8'/>")
a(f"<polygon points='1050,650 1075,695 1025,695' fill='#ffd400' stroke='{K}' stroke-width='3' stroke-linejoin='round'/>")
a(f"<text x='1050' y='690' text-anchor='middle' font-size='28' fill='{K}' {FONT}>!</text>")

a("</svg>")

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "step_quick_release.svg")
open(out, "w", encoding="utf-8").write("\n".join(o))
print(out)

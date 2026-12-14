"""
Gera uma IMAGEM (PNG) com o mapa de HOLDING REGISTERS do Modbus, para o
programador do CLP. Usa os endereços configurados em config/config.json
(Configurações > Holding registers) — rode de novo depois de mudar algum.

    python tools/gerar_mapa_registradores.py
    python tools/gerar_mapa_registradores.py --saida mapa.png

Precisa do Pillow (pip install pillow).
"""
import argparse
import copy
import json
import os
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from models.config_model import (CHARACTERISTICS, DATA_ITEMS, DEFAULT_CONFIG,  # noqa: E402
                                 STAGE_KEYS, _deep_merge, _migrate)
from models.inspection_flow_model import COMMAND_CODES, INPUT_TEXT, STATUS_TEXT  # noqa: E402

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# ---------------------------------------------------------------- aparência
W = 2400
MARGIN = 60
COLS = [("Reg", 130), ("Direção", 190), ("Informação", 560), ("Formato", 330), ("Valores / exemplo", 0)]
BG, INK, MUTED, GRID = (255, 255, 255), (30, 34, 40), (95, 104, 116), (214, 219, 226)
HEAD_BG, HEAD_INK = (36, 42, 51), (255, 255, 255)
SECTIONS = {   # cor da faixa (fundo da seção, cor da barra lateral)
    "op":    ((232, 240, 252), (47, 127, 209)),
    "geral": ((238, 241, 245), (110, 120, 135)),
    "cont":  ((243, 238, 250), (128, 90, 190)),
    "vt":    ((233, 246, 238), (31, 157, 85)),
    "vf":    ((230, 245, 245), (20, 140, 140)),
    "st":    ((253, 243, 230), (214, 130, 30)),
    "sf":    ((252, 236, 236), (200, 70, 70)),
}


def font(size, bold=False):
    names = (["arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"] if bold
             else ["arial.ttf", "Arial.ttf", "DejaVuSans.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default()


F_TITLE, F_SUB = font(46, True), font(24)
F_HEAD, F_SEC = font(24, True), font(24, True)
F_CELL, F_CELL_B, F_REG = font(22), font(22, True), font(30, True)
F_NOTE, F_NOTE_B = font(21), font(21, True)


def wrap(draw, text, fnt, width):
    """Quebra o texto em linhas que cabem em ``width`` px."""
    lines = []
    for para in str(text).split("\n"):
        cur = ""
        for word in para.split(" "):
            test = (cur + " " + word).strip()
            if draw.textlength(test, font=fnt) <= width or not cur:
                cur = test
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


# ---------------------------------------------------------------- conteúdo
def load_modbus():
    path = os.path.join(ROOT, "config", "config.json")
    data = copy.deepcopy(DEFAULT_CONFIG)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            data = _deep_merge(DEFAULT_CONFIG, _migrate(json.load(f)))   # sem gravar nada
    return data["modbus"]


def rows_for(mb):
    rmap = mb.get("register_map", {})

    def addr(key):
        e = rmap.get(key, {})
        return int(e.get("address", DATA_ITEMS[key][2])), bool(e.get("enabled", True))

    sec = []
    cmd = "  ·  ".join(f"{c} = {INPUT_TEXT[n]}" for c, n in COMMAND_CODES.items())
    sts = "  ·  ".join(f"{c} = {t}" for c, t in STATUS_TEXT.items() if c)
    sec.append(("op", "OPERAÇÃO E STATUS", [
        (int(mb.get("command_register", 100)), True, "CLP → PC", "Comando", "código",
         f"0 = nenhum  ·  {cmd}\nO PC executa e devolve 0 (confirmação de recebimento)."),
        (int(mb.get("status_register", 101)), True, "PC → CLP", "Status", "código",
         sts + "\nAprovado/reprovado ficam até o comando 3 (peça removida)."),
    ]))
    sec.append(("geral", "ESTADO DA INSPEÇÃO", [
        (*addr("estado"), "PC → CLP", "Estado do fluxo", "código",
         "1 aguardando torno · 2 inspecionando torno · 3 resultado torno · 4 aguardando fresa · "
         "5 inspecionando fresa · 6 resultado fresa · 99 falha"),
        (*addr("resultado"), "PC → CLP", "Resultado da última inspeção", "código",
         "0 nenhum · 1 aprovado · 2 reprovado"),
        (*addr("etapa"), "PC → CLP", "Etapa", "código", "0 nenhuma (falha) · 1 torno · 2 fresa"),
    ]))
    sec.append(("cont", "CONTADORES DE PRODUÇÃO", [
        (*addr(k), "PC → CLP", DATA_ITEMS[k][0].replace("Contador: ", "Peças "), "nº de peças",
         "Só o ciclo automático (comandos do CLP). Zera ao reiniciar o programa.")
        for k in ("cont_torno_ok", "cont_torno_nok", "cont_fresa_ok", "cont_fresa_nok")]))

    def values(stage):
        out = []
        for k in STAGE_KEYS[stage]:
            label, unit = CHARACTERISTICS[k]
            if unit == "un":
                fmt, ex = "inteiro", "ex.: 6 = 6 furos"
            else:
                fmt, ex = "mm × 100", "ex.: 12345 = 123,45 mm  ·  0 = não medida"
            out.append((*addr("val_" + k), "PC → CLP", label, fmt, ex))
        return out

    def status(stage):
        return [(*addr("res_" + k), "PC → CLP", CHARACTERISTICS[k][0], "código",
                 "0 não inspecionada · 1 aprovada · 2 reprovada") for k in STAGE_KEYS[stage]]

    sec.append(("vt", "VALOR DAS MEDIDAS — TORNO (vista lateral)", values("torno")))
    sec.append(("vf", "VALOR DAS MEDIDAS — FRESA (vista superior, só furos)", values("fresa")))
    sec.append(("st", "SITUAÇÃO DAS MEDIDAS — TORNO", status("torno")))
    sec.append(("sf", "SITUAÇÃO DAS MEDIDAS — FRESA", status("fresa")))
    return sec


NOTES = [
    ("Endereços:", "holding registers, endereço base 0. Cada informação tem o seu endereço, "
                   "escolhido em Configurações → Holding registers (esta imagem mostra os "
                   "endereços configurados quando foi gerada)."),
    ("Valores e situações:", "guardam a ÚLTIMA inspeção de cada etapa — depois da fresa, os "
                             "registradores do torno continuam com a peça do torno. O reset do "
                             "fluxo (comando 4) zera tudo."),
    ("Situação 0 (não inspecionada):", "medida desmarcada como 'Ativo' em Tolerâncias, ou etapa com "
                                       "'Usar as tolerâncias para aprovar/reprovar' desligado. O valor "
                                       "é enviado mesmo assim."),
    ("Limites:", "inteiro sem sinal de 16 bits: 0 a 65535 (até 655,35 mm). Negativos são enviados como 0."),
    ("Handshake:", "aguarde status 1 → escreva comando 1 (torno) ou 2 (fresa) → PC devolve comando 0 e "
                   "status 2 → aguarde status 3/4 → leia valores e situações → retire a peça e escreva "
                   "comando 3 → status volta a 1. Status 5 = falha: corrija e escreva comando 4."),
]


# ---------------------------------------------------------------- desenho
def render(mb) -> Image.Image:
    sections = rows_for(mb)
    col_w = [w for _, w in COLS]
    col_w[-1] = W - 2 * MARGIN - sum(col_w[:-1])
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    PAD_X, PAD_Y, LINE = 18, 16, 30

    # alturas
    def row_h(r):
        cells = [str(r[0]), r[2], r[3], r[4], r[5]]
        n = max(len(wrap(probe, t, F_CELL, col_w[i] - 2 * PAD_X)) for i, t in enumerate(cells))
        return max(64, n * LINE + 2 * PAD_Y)

    head_h, sec_h = 58, 52
    notes_lines = [wrap(probe, f"{a} {b}", F_NOTE, W - 2 * MARGIN - 40) for a, b in NOTES]
    notes_h = 70 + sum(len(l) * 31 + 14 for l in notes_lines)
    H = (MARGIN + 150 + head_h + sum(sec_h + sum(row_h(r) for r in rows) for _, _, rows in sections)
         + 40 + notes_h + MARGIN)

    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    y = MARGIN
    d.text((MARGIN, y), "Mapa de Holding Registers — Sistema de Visão (Modbus TCP)", font=F_TITLE, fill=INK)
    y += 62
    mode = {"servidor": "PC = servidor (escravo), CLP = mestre",
            "cliente": "PC = cliente (mestre), CLP = escravo",
            "simulacao": "modo simulação (sem CLP)"}.get(mb.get("mode"), mb.get("mode"))
    d.text((MARGIN, y), f"Inspeção de flange  ·  {mode}  ·  porta {mb.get('port', 502)}  ·  "
                        f"unit id {mb.get('unit_id', 1)}  ·  gerado em {datetime.now():%d/%m/%Y %H:%M}",
           font=F_SUB, fill=MUTED)
    y += 88

    # cabeçalho
    x = MARGIN
    d.rectangle([MARGIN, y, W - MARGIN, y + head_h], fill=HEAD_BG)
    for (name, _), w in zip(COLS, col_w):
        d.text((x + PAD_X, y + 16), name, font=F_HEAD, fill=HEAD_INK)
        x += w
    y += head_h

    for key, title, rows in sections:
        bg, bar = SECTIONS[key]
        d.rectangle([MARGIN, y, W - MARGIN, y + sec_h], fill=bar)
        d.text((MARGIN + PAD_X, y + 13), title, font=F_SEC, fill=(255, 255, 255))
        y += sec_h
        for r in rows:
            reg, enabled, direction, info, fmt, vals = r
            h = row_h(r)
            d.rectangle([MARGIN, y, W - MARGIN, y + h], fill=bg if enabled else (245, 245, 245))
            d.rectangle([MARGIN, y, MARGIN + 8, y + h], fill=bar)
            x = MARGIN
            cells = [(str(reg), F_REG, INK if enabled else MUTED),
                     (direction, F_CELL_B, bar),
                     (info + ("" if enabled else "  (NÃO enviado)"), F_CELL_B, INK if enabled else MUTED),
                     (fmt, F_CELL, INK),
                     (vals, F_CELL, MUTED if not enabled else INK)]
            for (text, fnt, color), w in zip(cells, col_w):
                lines = wrap(d, text, fnt if fnt is not F_REG else F_CELL, w - 2 * PAD_X)
                ty = y + (h - len(lines) * LINE) // 2 + (2 if fnt is not F_REG else -4)
                for ln in lines:
                    d.text((x + PAD_X + (6 if x == MARGIN else 0), ty), ln, font=fnt, fill=color)
                    ty += LINE
                x += w
            d.line([MARGIN, y + h, W - MARGIN, y + h], fill=GRID, width=2)
            xv = MARGIN
            for w in col_w[:-1]:          # divisórias só nas linhas de dados
                xv += w
                d.line([xv, y, xv, y + h], fill=GRID, width=2)
            y += h
    top = MARGIN + 150
    d.rectangle([MARGIN, top, W - MARGIN, y], outline=(160, 168, 178), width=2)

    # notas
    y += 40
    d.text((MARGIN, y), "Observações", font=F_HEAD, fill=INK)
    y += 50
    for (label, text), lines in zip(NOTES, notes_lines):
        d.ellipse([MARGIN + 4, y + 9, MARGIN + 16, y + 21], fill=(47, 127, 209))
        first = True
        for ln in lines:
            x0 = MARGIN + 34
            if first and ln.startswith(label):
                d.text((x0, y), label, font=F_NOTE_B, fill=INK)
                x0 += d.textlength(label + " ", font=F_NOTE_B)
                ln = ln[len(label):].lstrip()
            d.text((x0, y), ln, font=F_NOTE, fill=INK)
            y += 31
            first = False
        y += 14
    return img


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--saida", default=os.path.join(ROOT, "docs", "mapa_holding_registers.png"))
    a = ap.parse_args()
    img = render(load_modbus())
    os.makedirs(os.path.dirname(a.saida), exist_ok=True)
    img.save(a.saida, dpi=(200, 200))
    print(f"Mapa salvo em: {a.saida}")


if __name__ == "__main__":
    main()

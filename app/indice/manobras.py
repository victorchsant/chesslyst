"""Manobras: o caminho que uma peça fez (dois lances ou mais) até um lance que teve efeito confirmado pela engine.

Roda depois da análise lance a lance. Não adivinha intenção: diz por onde a peça passou e o que aconteceu no fim do caminho
(xeque-mate, ataque duplo, cravada, ganho de material, único lance que resolvia, posto avançado ou apoio a um desses golpes).
"""
from __future__ import annotations
import chess

from .explica import VAL, _seq, _ideias, _minusc, _mlance, _notacao, e_retomada, troca_igual, tomada_de
from .posicional import mc
from .i18n import T, P
from .marcas import marca, citadas, COR, RUIM

INTERVALO = 14          # meios-lances: mais que isso entre dois passos da peça e já não é o mesmo caminho
BOAS = ("brilhante", "melhor", "excelente", "bom")
ALVO = {100: "mate", 70: "garfo", 55: "cravada", 60: "material", 50: "unico", 30: "posto"}      # peso -> o que há no fim; os demais são apoio
PECAS = (chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN)
NOME = {chess.KNIGHT: "cavalo", chess.BISHOP: "bispo", chess.ROOK: "torre", chess.QUEEN: "dama"}


def trilhas(rows, fens):
    """Para cada lance jogado, o caminho da peça que se moveu: [(índice, de, para)], do passo mais antigo ao atual."""
    hist, out = {}, {}
    for k, r in enumerate(rows):
        if not r.get("uci"): continue
        b = chess.Board(fens[k]); m = chess.Move.from_uci(r["uci"])
        passos = hist.pop(m.from_square, [])
        if passos and k - passos[-1][0] > INTERVALO: passos = []
        hist.pop(m.to_square, None)
        if b.is_en_passant(m): hist.pop(chess.square(chess.square_file(m.to_square), chess.square_rank(m.from_square)), None)
        if b.is_castling(m):
            linha = chess.square_rank(m.from_square); curto = chess.square_file(m.to_square) == 6
            hist.pop(chess.square(7 if curto else 0, linha), None)
        passos = [] if m.promotion or b.is_castling(m) else passos + [(k, m.from_square, m.to_square)]
        # ida e volta não é caminho: guarda só o trecho sem casa repetida
        while passos:
            casas = [passos[0][1]] + [p[2] for p in passos]
            rep = next((j for j in range(len(casas) - 1, 0, -1) if casas[j] in casas[:j]), None)
            if rep is None: break
            passos = passos[casas.index(casas[rep]) + (1 if casas.index(casas[rep]) == 0 else 0):]
        hist[m.to_square] = passos
        out[k] = list(passos)
    return out


def _ganho(raw, fen_ant=None):
    """Lance jogado ganha material na linha da engine, com a avaliação confirmando? -> a sequência, ou None."""
    pv = raw.get("pv_jogado"); jogado = raw.get("jogado")
    if not pv or not jogado: return None
    cp, mate = jogado
    if not ((mate is not None and mate > 0) or (cp is not None and cp >= 100)): return None
    seq = _seq(chess.Board(raw["fen"]), pv, tomada=raw.get("tomada"))
    return seq if seq["liquido"] >= 1.5 and seq["ganhou"] else None


def _peca_participa(pv, casa):
    """A peça que chegou em `casa` faz uma das capturas da linha (o primeiro lance de `pv` é o que a levou até lá)."""
    for j in range(2, min(len(pv), 7), 2):
        m = chess.Move.from_uci(pv[j])
        if m.from_square == casa: return j
    return None


def _no_posto(rows, k, casa):
    """Por quantos meios-lances a peça continua na casa depois do lance k. -> (meios-lances, até o fim?)."""
    n = 0
    for r in rows[k + 1:]:
        u = r.get("uci")
        if not u: return n, True
        if chess.parse_square(u[:2]) == casa or chess.parse_square(u[2:4]) == casa: return n, False
        n += 1
    return n, True


def _golpe(rows, raws, k):
    """O lance k é um golpe por si (mate, ganho de material ou o único que resolvia)? -> (peso, tipo) ou None."""
    r = rows[k]
    if r.get("jogada_classe_id") not in BOAS: return None
    b = chess.Board(raws[k]["fen"]); m = chess.Move.from_uci(r["uci"]); b.push(m)
    if b.is_checkmate(): return 90, "mate"
    if _ganho(raws[k]) and not e_retomada(chess.Board(raws[k]["fen"]), r["uci"], raws[k].get("tomada")): return 45, "material"
    if (r.get("critico") or {}).get("achou"): return 40, "unico"
    return None


def _rotulo(fens, rows, k):
    b = chess.Board(fens[k])
    return f"{b.fullmove_number}{'.' if b.turn else '…'}", b


def _lance(rows, fens, k):
    n, b = _rotulo(fens, rows, k)
    return n + _mlance(b, chess.Move.from_uci(rows[k]["uci"]), rows[k]["move"])


def _efeito_final(rows, raws, fens, k, passos):
    """O que o último passo do caminho conseguiu. -> (peso, frase, setas extras) ou None."""
    r = rows[k]; raw = raws[k]
    b = chess.Board(fens[k]); m = chess.Move.from_uci(r["uci"]); casa = m.to_square; s = chess.square_name(casa)
    peca = b.piece_type_at(m.from_square)
    if e_retomada(b, r["uci"], raw.get("tomada")): return None
    d = b.copy(); d.push(m)
    if d.is_checkmate(): return 100, T("mn.mate"), []
    ideias = _ideias(b, m)
    for ident, peso in (("garfo", 70), ("cravada", 55)):
        y = next((x for x in ideias if x[0] == ident), None)
        if y: return peso, T("mn.ideia", s=s, f=_minusc(y[1])), [[s, c[0], RUIM] for c in citadas(y[1])]
    seq = None if b.is_capture(m) else _ganho(raw)          # a captura em si não é manobra: vale chegar e passar a ganhar
    if seq:
        pv = raw["pv_jogado"]
        j = _peca_participa(pv, casa)
        if j is not None:
            fim = max(j + 1, max((i + 1 for i, p in enumerate(seq["passos"]) if p["cap"]), default=1))
            return 60, T("mn.material", l=_notacao(b, pv[:fim], fim)), []
    avancada = (chess.square_rank(casa) if b.turn else 7 - chess.square_rank(casa)) >= 4      # no campo do adversário
    if avancada and (r.get("critico") or {}).get("achou"): return 50, T("mn.unico", x=_lance(rows, fens, k)), []
    if peca in (chess.KNIGHT, chess.BISHOP) and any(x[0] == "posto" for x in ideias):
        n, ate_o_fim = _no_posto(rows, k, casa)
        if n >= 6: return 30, T("mn.posto_fim" if ate_o_fim else "mn.posto", s=s, n=(n + 1) // 2), []
    # a peça fica ali sustentando um golpe de outra
    for j in range(k + 2, min(len(rows), k + 9), 2):
        if not rows[j].get("uci") or any(rows[i].get("uci") and chess.parse_square(rows[i]["uci"][:2]) == casa for i in range(k + 1, j)): break
        if any(rows[i].get("uci") and chess.parse_square(rows[i]["uci"][2:4]) == casa for i in range(k + 1, j)): break
        g = _golpe(rows, raws, j)
        if not g: continue
        bj = chess.Board(fens[j]); mj = chess.Move.from_uci(rows[j]["uci"])
        if mj.from_square == casa or casa not in bj.attackers(bj.turn, mj.to_square): continue
        peso, tipo = g
        return peso, T("mn.apoia", s=s, d=chess.square_name(mj.to_square), x=_lance(rows, fens, j), q=T("mn.q_" + tipo)), \
            [[s, chess.square_name(mj.to_square), RUIM]]
    return None


def manobras(rows, raws, fens, limite=3):
    """As manobras mais marcantes da partida, na ordem em que terminam. -> [dict(k, ini, lado, peca, casas, setas, html, ...)]."""
    achadas = []
    caminhos = trilhas(rows, fens)
    for k, passos in caminhos.items():
        r = rows[k]
        if len(passos) < 2 or r.get("jogada_classe_id") not in BOAS or k >= len(raws): continue
        if (raws[k].get("book_games") or 0) >= 20: continue           # ainda é teoria de abertura: o caminho é o conhecido
        if any(rows[i].get("jogada_classe_id") in ("erro", "grave") for i, _, _ in passos): continue
        b = chess.Board(fens[k]); m = chess.Move.from_uci(r["uci"])
        peca = b.piece_type_at(m.from_square)
        if peca not in PECAS: continue
        capturas = sum(chess.Board(fens[i]).is_capture(chess.Move.from_uci(rows[i]["uci"])) for i, _, _ in passos[:-1])
        if capturas > 1: continue                              # peça colhendo material pelo caminho não é manobra
        ef = _efeito_final(rows, raws, fens, k, passos)
        if not ef or (peca == chess.QUEEN and ef[0] <= 50): continue   # a dama anda muito: só quando o fim é um golpe
        peso, frase, extra = ef
        if b.fullmove_number <= 10 and peso < 60: continue            # nos primeiros lances é desenvolvimento, salvo se der golpe
        achadas.append((peso, len(passos), k, passos, peca, b.turn, frase, extra))
    escolhidas, usados = [], set()
    for peso, n, k, passos, peca, cor, frase, extra in sorted(achadas, key=lambda a: (-a[0], -a[1], a[2])):
        meus = {i for i, _, _ in passos}
        if meus & usados: continue
        usados |= meus
        escolhidas.append(_monta(rows, raws, fens, k, passos, peca, cor, frase, extra, ALVO.get(peso, "apoio")))
        if len(escolhidas) == limite: break
    return sorted(escolhidas, key=lambda x: x["k"])


def _previsto(raw, fens, passos):
    """Até onde a linha calculada no primeiro passo já levava a mesma peça. -> casa, ou None se não previa o passo seguinte."""
    pv = raw.get("pv_jogado") or []
    casa, proximo, achada = passos[0][2], 1, None
    if not pv or pv[0][:4] != chess.square_name(passos[0][1]) + chess.square_name(casa): return None
    for u in pv[2::2]:
        m = chess.Move.from_uci(u)
        if m.from_square != casa: continue
        if proximo >= len(passos) or m.to_square != passos[proximo][2]: break
        casa, proximo = m.to_square, proximo + 1
        achada = chess.square_name(casa)
    return achada


def _monta(rows, raws, fens, k, passos, peca, cor, frase, extra, alvo):
    casas = [chess.square_name(passos[0][1])] + [chess.square_name(p[2]) for p in passos]
    lances = [_lance(rows, fens, i) for i, _, _ in passos]
    lista = ", ".join(lances[:-1]) + T("db.e") + lances[-1]
    lado = "B" if cor else "P"
    caminho = mc(" → ".join(casas), casas, lado, seta=",".join(casas[i] + casas[i + 1] for i in range(len(passos))), tipo="tinta")
    artigo = T("mn.p_" + NOME[peca])
    html = T("mn.texto", p=artigo[:1].upper() + artigo[1:], l=T("w.brancas") if cor else T("w.pretas"), c=caminho, n=len(passos), x=lista) + " " + frase
    setas = [[casas[i], casas[i + 1], COR[cor], str(i + 1)] for i in range(len(passos))] + extra
    ini = passos[0][0]
    depois = chess.Board(fens[k]); depois.push_uci(rows[k]["uci"])
    nota = T("mk.depois", x=_rotulo(fens, rows, k)[0] + rows[k]["move"])
    comeco = T("mn.comeca", a=T("mn.a_" + alvo), p=artigo, l=T("w.brancas") if cor else T("w.pretas"), c=caminho, x=_lance(rows, fens, k), f=frase)
    if (s := _previsto(raws[ini], fens, passos)): comeco += " " + T("mn.previa", s=s)
    do_caminho = setas[:len(passos)]                              # no diagrama de partida, só o caminho
    antes = _rotulo(fens, rows, ini)[0] + rows[ini]["move"]
    return dict(k=k, ini=ini, lado=lado, peca=NOME[peca], casas=casas, setas=do_caminho, html=html, html_ini=comeco, fen=fens[ini],
                marca=marca([[c, lado, "tinta"] for c in casas], do_caminho, fens[ini], T("mk.antes", x=antes)),
                titulo=T("mn.titulo_" + NOME[peca]), legenda_fig=T("lv.fig_antes", x=antes),
                fen_fim=depois.fen(), setas_fim=setas, marca_fim=marca([[c, lado, "tinta"] for c in casas], setas, depois.fen(), nota),
                legenda_fig_fim=T("lv.fig_apos", x=_rotulo(fens, rows, k)[0] + rows[k]["move"]))


def na_linha(fen, ucis, tomada=None):
    """A mesma ideia numa linha da engine: uma peça que anda duas vezes ou mais e termina em mate, ataque duplo, cravada ou captura que ganha."""
    b = chess.Board(fen); hist = {}; seq = _seq(b, ucis, len(ucis or []), tomada=tomada)
    primeiro = b.turn; melhor = None
    for j, u in enumerate(ucis or []):
        m = chess.Move.from_uci(u)
        if m not in b.legal_moves: break
        passos = hist.pop(m.from_square, []); hist.pop(m.to_square, None)
        passos = [] if m.promotion or b.is_castling(m) else passos + [(j, m.from_square, m.to_square, b.fullmove_number, b.turn, b.san(m))]
        if b.is_castling(m): hist.pop(chess.square(7 if chess.square_file(m.to_square) == 6 else 0, chess.square_rank(m.from_square)), None)
        hist[m.to_square] = passos
        peca = b.piece_type_at(m.from_square)
        casas = [passos[0][1]] + [p[2] for p in passos] if passos else []
        if b.turn == primeiro and peca in PECAS and len(passos) >= 2 and len(set(casas)) == len(casas) and j < len(seq["passos"]):
            d = b.copy(); d.push(m)
            efeito = None
            if d.is_checkmate(): efeito = (100, T("mn.mate"))
            else:
                y = next((x for x in _ideias(b, m) if x[0] in ("garfo", "cravada")), None)
                if y: efeito = (70, T("mn.ideia", s=chess.square_name(m.to_square), f=_minusc(y[1])))
                elif b.is_capture(m) and seq["liquido"] >= 1.5 and seq["ganhou"] and VAL.get(b.piece_type_at(m.to_square), 1) >= 3 \
                        and not troca_igual(b, m, seq["passos"][j:]):
                    efeito = (60, T("mn.ganha_linha", s=chess.square_name(m.to_square)))
            if efeito and (not melhor or efeito[0] > melhor[0]): melhor = (efeito[0], efeito[1], passos, peca, b.turn, j)
        b.push(m)
    if not melhor: return None
    peso, frase, passos, peca, cor, fim = melhor
    casas = [chess.square_name(passos[0][1])] + [chess.square_name(p[2]) for p in passos]
    lances = [f"{n}{'.' if v else '…'}{san}" for _, _, _, n, v, san in passos]
    lado = "B" if cor else "P"
    html = T("mn.linha", p=T("mn.p_" + NOME[peca]), l=T("w.brancas") if cor else T("w.pretas"), c=mc(" → ".join(casas), casas, lado, seta=",".join(casas[i] + casas[i + 1] for i in range(len(passos))), tipo="tinta"),
             x=", ".join(lances[:-1]) + T("db.e") + lances[-1]) + " " + frase
    setas = [[casas[i], casas[i + 1], COR[cor], str(i + 1)] for i in range(len(passos))]
    return dict(html=html, marca=marca([[c, lado, "tinta"] for c in casas], setas, fen, ""), peso=peso, peca=peca, primeiro=passos[0][0], fim=fim)


def plano(raw):
    """Antes de acontecer: o melhor lance é o primeiro passo de um caminho que a linha da engine leva a mate, ataque duplo ou
    (logo em seguida) cravada. -> frase ou None."""
    linha = (raw.get("linhas") or [None])[0]
    if not linha or (raw.get("book_games") or 0) >= 20: return None
    b = chess.Board(raw["fen"]); cp, mate = linha.get("cp"), linha.get("mate")
    if b.fullmove_number <= 10: return None
    if mate is not None:
        if (mate > 0) != bool(b.turn): return None
    elif cp is None or (cp if b.turn else -cp) < -50: return None
    a = na_linha(raw["fen"], linha.get("pv_uci"), raw.get("tomada"))
    if not a or a["primeiro"] != 0 or a["peca"] == chess.QUEEN: return None
    if not (a["peso"] in (100, 70) and a["fim"] <= 6 or a["peso"] == 55 and a["fim"] <= 2): return None
    return T("mn.plano") + " " + a["html"]

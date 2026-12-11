"""O relatório em formato de livro (o PDF): poucos diagramas, cada um ao lado de uma explicação.

Cada "linha" é um diagrama com texto, e cabem cerca de três por página:
 - "abertura": a posição a que a abertura levou;
 - "trecho": vários lances da partida resumidos, com as ideias do jogo (o que mudou, o que se trocou, os planos);
 - "momento": a posição em que a partida se decide, com o lance indicado e a linha da engine;
 - "variante": a posição a que a linha decisiva da engine chegaria.

As ideias saem de regras sobre a própria análise (nada de palpite): um lance só é citado como ideia quando a engine
o considera bom.
"""
from __future__ import annotations
import re
import chess
from .critico import estado
from .focos import fases, fase_de, focos
from .explica import _mlance, _notacao, _fmt_av, _ideias, _minusc, _lista, _material, _seq, _ART_PT, _ART_EN
from .manobras import manobras, na_linha
from .posicional import mc, peoes_passados, peoes_isolados, peoes_dobrados, bispos_maus
from .i18n import T, lang
from .relogio import fmt as fmt_tempo
from .marcas import marca, vazia, citadas, lances_citados, do_texto, do_lance, da_linha, COR, BOA, RUIM
from .posicional import pecas_desprotegidas, desprotegida

MAX_PASSOS_ATE = 10     # quantos lances o passador de um momento mostra antes da posição
MIN_TRECHO = 6          # meios-lances: menos que isso entra junto do momento seguinte
MAX_TRECHO = 24         # um trecho maior é dividido
MAX_VARIANTES = 3       # diagramas de variante (os momentos que mais custaram)
FORTES = ["qualidade", "devolve", "garfo", "cravada", "dobra", "setima", "posto", "passado", "aberta", "semi", "fianchetto", "quebra"]
BOAS = ("brilhante", "melhor", "excelente")
FRACAS = ("imprecisao", "erro", "grave")
SINAIS = {"brilhante": "!!", "imprecisao": "?!", "erro": "?", "grave": "??"}   # "excelente" não leva "!": é um pouco abaixo do melhor


def _numero(b):
    return f"{b.fullmove_number}." if b.turn else f"{b.fullmove_number}…"


def _lado(c):
    return T("w.brancas") if c else T("w.pretas")


def _junta(itens):
    return itens[0] if len(itens) == 1 else ", ".join(itens[:-1]) + T("db.e") + itens[-1]


def _aval(r):
    if r.get("engine_cp") is None and r.get("engine_mate") is None: return ""
    return _fmt_av(r["engine_cp"], r["engine_mate"])


def _fim_de(rows, fens, b):
    """Posição depois do lance b-1 (a do começo do lance b)."""
    if b < len(fens): return chess.Board(fens[b])
    t = chess.Board(fens[b - 1]); t.push(chess.Move.from_uci(rows[b - 1]["uci"]))
    return t


def _lance_txt(rows, fens, i):
    t = chess.Board(fens[i])
    return _numero(t) + _mlance(t, chess.Move.from_uci(rows[i]["uci"]), rows[i]["move"]) + SINAIS.get(rows[i].get("jogada_classe_id"), "")


def _notacao_jogo(rows, fens, a, b):
    out = []
    for i in range(a, b):
        if not rows[i].get("move"): continue
        t = chess.Board(fens[i])
        x = _lance_txt(rows, fens, i)
        out.append(x if (t.turn or i == a) else x.split("…", 1)[1])
    return " ".join(out)


# ---------------------------------------------------------------- sequências do passador
def _sequencia(rotulo, fen0, ucis, cor="#2563eb"):
    """Posições de uma sequência de lances: a inicial e a de depois de cada lance."""
    b = chess.Board(fen0); passos = [dict(fen=b.fen(), uci="", rotulo="")]
    for u in ucis:
        m = chess.Move.from_uci(u)
        if m not in b.legal_moves: break
        x = _numero(b) + b.san(m)
        b.push(m); passos.append(dict(fen=b.fen(), uci=u, rotulo=x))
    return dict(rotulo=rotulo, cor=cor, passos=passos) if len(passos) > 1 else None


def _paragrafos_focos(lista):
    out = []
    for f in lista:
        if f.get("itens"):      # táticas: um item por golpe
            out.append(dict(rotulo=f["nome"], html="", cab=True, foco=f["id"]))
            out += [dict(rotulo="", html=x["html"], item=True, marca=x["marca"]) for x in f["itens"]]
        else:
            out.append(dict(rotulo=f["nome"], html=f["html"], foco=f["id"], marca=f["marca"]))
    return out


def _grupo(rotulo, itens):
    """Um título e os seus itens recuados."""
    return ([dict(rotulo=rotulo, html="", cab=True)] + [dict(dict(rotulo="", item=True), **x) for x in itens]) if itens else []


def _item_variante(rotulo, notacao, cor, seq, fen, ucis):
    return dict(rotulo=rotulo, html=notacao, lances=True, item=True, cor=cor, seq=seq, marca=da_linha(fen, ucis, cor))


def _soltas_marcas(b, limite=4):
    """Peças atacadas mais vezes do que defendidas: anel vermelho no diagrama."""
    out = []
    for cor in (True, False):
        for sq in pecas_desprotegidas(b, cor):
            if b.piece_type_at(sq) != chess.PAWN and b.attackers(not cor, sq) and desprotegida(b, sq, cor):
                out.append([chess.square_name(sq), "D", "anel"])
    return out[:limite]


def _completa_marcas(l):
    """Todo comentário sem marca própria ganha a automática (casas e lances citados); marcas vazias são descartadas."""
    for p in l["paragrafos"]:
        if p.get("cab"): continue
        if "marca" not in p and not p.get("lances"): p["marca"] = do_texto(p["html"], l["fen"])
        if p.get("marca") is not None and vazia(p["marca"]): p["marca"] = None
    return l


# ---------------------------------------------------------------- o que mudou entre duas posições
def _trocas(ini: chess.Board, fim: chess.Board):
    """-> (frase das peças que saíram, frase do saldo de material)."""
    nomes = {chess.QUEEN: "p.dama", chess.ROOK: "p.torre", chess.BISHOP: "p.bispo", chess.KNIGHT: "p.cavalo"}
    sairam = {}
    for c in (True, False):
        sairam[c] = [t for t in nomes for _ in range(max(0, len(ini.pieces(t, c)) - len(fim.pieces(t, c))))]
    pares = list(zip(sairam[True], sairam[False]))
    frases = []
    if pares:
        grupos = {}
        for par in pares: grupos[par] = grupos.get(par, 0) + 1
        itens = []
        for (w, p), n in grupos.items():
            x = T("lv.contra", a=T(f"lv.{nomes[w]}"), b=T(f"lv.{nomes[p]}"))
            itens.append(x + (f" (×{n})" if n > 1 else ""))
        frases.append(T("lv.trocas", l=_junta(itens)))
    saldo = round((_material(fim) - _material(ini)) / 100)
    mat = ""
    if abs(saldo) >= 1: mat = T("lv.saldo", l=_lado(saldo > 0), n=abs(saldo), p=T("lv.ponto1" if abs(saldo) == 1 else "lv.pontos"))
    return " ".join(frases), mat


def _estrutura(ini: chess.Board, fim: chess.Board):
    """Peões passados, isolados, dobrados e bispos ruins que surgiram. -> (frase, casas para marcar no diagrama)."""
    frases, casas = [], []
    for c in (True, False):
        itens = []
        for chave, funcao in (("lv.passado", peoes_passados), ("lv.isolado", peoes_isolados), ("lv.dobrado", peoes_dobrados)):
            antes, depois = funcao(ini, c), funcao(fim, c)
            if len(depois) <= len(antes): continue
            colunas = {chess.square_file(s) for s in antes}
            novos = [s for s in depois if chess.square_file(s) not in colunas] or list(depois)
            nomes = [chess.square_name(s) for s in novos[:3]]
            itens.append(T(chave if len(nomes) == 1 else chave + "s", s=mc(_junta(nomes), nomes, "B" if c else "P")))
            casas += [[n, "B" if c else "P", "anel"] for n in nomes]
        if len(bispos_maus(fim, c)) > len(bispos_maus(ini, c)):
            s, meus = bispos_maus(fim, c)[0]
            itens.append(T("lv.bispo_ruim", s=mc(chess.square_name(s), [chess.square_name(x) for x in [s] + meus], "B" if c else "P")))
            casas.append([chess.square_name(s), "B" if c else "P", "anel"])
        if itens: frases.append(T("lv.passou_a_ter", l=_lado(c), i=_junta(itens)))
    return " ".join(frases), casas[:6]


def _a_favor(r):
    """O que a análise de posição aponta a favor de cada lado (grupos com peso, fora o material)."""
    por = {True: [], False: []}
    for g in sorted(r.get("posicao_grupos") or [], key=lambda g: -abs(g["cp"])):
        if g["id"] != "material" and abs(g["cp"]) >= 30: por[g["cp"] > 0].append(T("gv." + g["id"]))
    frases = [T("lv.favor", l=_lado(c), i=_junta(por[c][:2])) for c in (True, False) if por[c]]
    return " ".join(frases)


def _retoma_anterior(rows, fens, i):
    """O lance i retoma na casa em que o lance anterior capturou (a troca só se completa nele)."""
    if i <= 0 or i >= len(rows) or not rows[i].get("uci") or not rows[i - 1].get("uci"): return False
    if rows[i]["uci"][2:4] != rows[i - 1]["uci"][2:4]: return False
    antes = chess.Board(fens[i - 1]); atual = chess.Board(fens[i])
    return antes.is_capture(chess.Move.from_uci(rows[i - 1]["uci"])) and atual.is_capture(chess.Move.from_uci(rows[i]["uci"]))


def _promocao_tomada(rows, i):
    """O lance i promove e a peça nova é capturada logo em seguida: a conta de material só vale depois disso."""
    if i < 0 or i >= len(rows) or len(rows[i].get("uci") or "") != 5: return False
    casa = rows[i]["uci"][2:4]
    for r in rows[i + 1:i + 4]:
        u = r.get("uci") or ""
        if u[:2] == casa: return False
        if u[2:4] == casa: return True
    return False


def _antes_da_troca(rows, fens, i):
    """De onde contar o material: se o lance i só retoma, a conta começa antes da captura que ele responde."""
    while True:
        if _retoma_anterior(rows, fens, i): i -= 1
        elif i > 0 and _promocao_tomada(rows, i - 1): i -= 1
        else: break
    return i


def reflexoes(rows, minimo=600, quantas=2):
    """As jogadas em que mais se pensou na partida (pelo menos `minimo` segundos)."""
    longas = [i for i, r in enumerate(rows) if r.get("move") and (r.get("tempo_gasto") or 0) >= minimo]
    return sorted(sorted(longas, key=lambda i: -rows[i]["tempo_gasto"])[:quantas])


def _par_reflexao(rows, fens, i):
    r = rows[i]; t = chess.Board(fens[i]); x = _lance_txt(rows, fens, i)
    melhor = (r.get("linhas") or [None])[0]
    html = T("lv.refletiu", x=x, l=_lado(r["side"] == "B"), t=fmt_tempo(r["tempo_gasto"]))
    setas = [[r["uci"][:2], r["uci"][2:4], COR[t.turn]]]
    if melhor and melhor["uci"] != r["uci"]:
        chave = "lv.refletiu_quase" if r.get("jogada_classe_id") == "excelente" else "lv.refletiu_outro"   # quase igual não é "preferia outro"
        html += " " + T(chave, m=_mlance(t, chess.Move.from_uci(melhor["uci"]), melhor["san"]))
        setas.append([melhor["uci"][:2], melhor["uci"][2:4], BOA])
    else:
        html += " " + T("lv.refletiu_igual")
    return dict(rotulo=T("lv.r_relogio"), html=html, marca=marca([], setas, fens[i], T("mk.antes", x=_numero(t) + r["move"])))


def _ideias_jogo(rows, fens, a, b, limite=3):
    """Os lances do trecho com uma ideia clara, que a engine aprova. -> itens (na ordem da partida), cada um com a marca."""
    achadas = []
    for i in range(a, b):
        r = rows[i]
        if not r.get("uci") or r.get("jogada_classe_id") not in BOAS: continue
        t = chess.Board(fens[i])
        y = _ideias(t, chess.Move.from_uci(r["uci"]))
        if y and y[0][0] in FORTES and y[0][0] != "quebra": achadas.append((FORTES.index(y[0][0]), i, y[0][0], y[0][1]))
    escolhidas, tipos = [], set()
    for _, i, tipo, frase in sorted(achadas):
        if tipo in tipos: continue
        tipos.add(tipo); escolhidas.append((i, frase))
        if len(escolhidas) == limite: break
    out = []
    for i, f in sorted(escolhidas):
        t = chess.Board(fens[i])
        html = T("lv.ideia", m=_lance_txt(rows, fens, i), l=_lado(rows[i]["side"] == "B"), f=_minusc(f))
        alvos = [x[0] for x in citadas(f)]
        out.append(dict(html=html, marca=do_lance(fens[i], rows[i]["uci"], COR[t.turn], citadas(f), T("mk.antes", x=_numero(t) + rows[i]["move"]), alvos)))
    return out


def _acumulo(rows, a, b):
    """A vantagem que se formou em vários lances do mesmo lado, mesmo sem nenhum erro isolado.
    -> (lado que perdeu, lances que mais custaram, na ordem da partida, posição final) ou None."""
    fim = min(b, len(rows) - 1)
    if fim <= a or not _aval(rows[a]) or not _aval(rows[fim]): return None
    queda = rows[fim]["engine_brancas"] - rows[a]["engine_brancas"]
    if abs(queda) < 10: return None
    lado = "B" if queda < 0 else "P"
    custo = lambda i: rows[i].get("jogado_perda") or 0
    idx = [i for i in range(a, fim) if rows[i]["side"] == lado and rows[i].get("uci") and custo(i) >= 1.5 and _aval(rows[i]) and _aval(rows[i + 1])]
    maiores = sorted(idx, key=lambda i: -custo(i))[:4]
    # só quando os lances listados explicam a mudança; senão ela veio de a engine reavaliar a posição aos poucos
    if len(maiores) < 2 or sum(map(custo, maiores)) < 0.5 * abs(queda): return None
    return lado, sorted(maiores), fim


def _avaliacao_trecho(rows, a, b):
    seg = [r for r in rows[a:min(b + 1, len(rows))] if _aval(r)]
    if not seg: return ""
    estados = [estado(r["engine_brancas"]) for r in seg]
    menor, maior = min(seg, key=lambda r: r["engine_brancas"]), max(seg, key=lambda r: r["engine_brancas"])
    # o mesmo lado à frente o trecho inteiro (0,5 ou mais), sem chegar a posição ganha: não se chama de equilíbrio
    cps = [r.get("engine_cp") for r in seg]
    if 0 in estados and None not in cps and (min(cps) >= 50 or max(cps) <= -50) and max(map(abs, estados)) <= 1:
        brancas = cps[0] > 0
        nome = T("mc.e1" if brancas else "mc.e-1") if any(estados) else T("mc.e0_leve", l=T("w.brancas") if brancas else T("w.pretas"))
        if _aval(menor) == _aval(maior): return T("lv.av_igual1", e=nome, a=_aval(menor))
        return T("lv.av_igual", e=nome, a=_aval(menor), b=_aval(maior))
    if len(set(estados)) == 1:
        if _aval(menor) == _aval(maior): return T("lv.av_igual1", e=T(f"mc.e{estados[0]}"), a=_aval(menor))
        return T("lv.av_igual", e=T(f"mc.e{estados[0]}"), a=_aval(menor), b=_aval(maior))
    if estados[0] == estados[-1]:
        return T("lv.av_voltou", e=T(f"mc.e{estados[0]}"), a=_aval(menor), b=_aval(maior))
    return T("lv.av_mudou", de=T(f"mc.e{estados[0]}"), para=T(f"mc.e{estados[-1]}"), a=_aval(seg[0]), b=_aval(seg[-1]))


def _linha_trecho(rows, fens, a, b, titulo, fase, tipo="trecho", extra="", pensadas=()):
    ini, fim = chess.Board(fens[a]), _fim_de(rows, fens, b)
    pecas, saldo = _trocas(chess.Board(fens[_antes_da_troca(rows, fens, a)]), fim)
    estrutura, casas = _estrutura(ini, fim)
    aberta = _retoma_anterior(rows, fens, b) or _promocao_tomada(rows, b - 1)       # o trecho acaba no meio de uma troca: saldo e estrutura ainda não valem
    if aberta: pecas, saldo, estrutura, casas = "", "", "", []
    ideias = _ideias_jogo(rows, fens, a, b, 2 if tipo == "abertura" else 3)
    deslizes = [i for i in range(a, b) if rows[i].get("jogada_classe_id") in FRACAS]
    lista = focos(rows, fens, fase, a, b)
    if aberta: lista = [f for f in lista if f["id"] not in ("material", "debilidades", "peoes", "protecao")]
    par = []
    if extra: par.append(dict(rotulo="", html=extra, marca=None))
    par.append(dict(rotulo=T("lv.r_lances"), html=_notacao_jogo(rows, fens, a, b), lances=True, seq=0))
    corpo = " ".join(x for x in (_avaliacao_trecho(rows, a, b) if tipo != "abertura" else "", pecas, saldo) if x)
    if fim.is_checkmate(): corpo = " ".join(x for x in (pecas, T("lv.fim_mate")) if x)
    if aberta: corpo = " ".join(x for x in (corpo, T("lv.promo_aberta" if _promocao_tomada(rows, b - 1) else "lv.troca_aberta", s=rows[b - 1]["uci"][2:4])) if x)
    if corpo: par.append(dict(rotulo=T("lv.r_correu"), html=corpo))
    par += [_par_reflexao(rows, fens, i) for i in pensadas if a <= i < b]
    par += _grupo(T("lv.r_ideias"), ideias)
    soma = _acumulo(rows, a, b) if tipo != "abertura" else None
    if soma:
        lado, quais, ate = soma
        chave = "lv.acumulo" if any(i in deslizes and rows[i]["side"] == lado for i in range(a, b)) else "lv.acumulo_pequenas"
        itens = [dict(html=T(chave, l=T("w.brancas" if lado == "B" else "w.pretas"), a=_aval(rows[a]), b=_aval(rows[ate])), marca=None)]
        for i in quais:
            r = rows[i]; t = chess.Board(fens[i])
            x = T("lv.acumulo_item", m=_lance_txt(rows, fens, i), a=_aval(r), b=_aval(rows[i + 1]))
            setas = [[r["uci"][:2], r["uci"][2:4], RUIM]]
            melhor = r["linhas"][0] if r.get("linhas") else None
            if melhor and melhor["uci"] != r["uci"]:
                x += " " + T("lv.preferia", m=_mlance(t, chess.Move.from_uci(melhor["uci"]), melhor["san"]))
                setas.append([melhor["uci"][:2], melhor["uci"][2:4], BOA])
            itens.append(dict(html=x + ".", marca=marca([], setas, fens[i], T("mk.antes", x=_numero(t) + r["move"]))))
        par += _grupo(T("lv.r_acumulo"), itens)
        deslizes = [i for i in deslizes if i not in quais]
    if deslizes:
        itens = []
        for i in sorted(sorted(deslizes, key=lambda i: -(rows[i].get("jogado_perda") or 0))[:3]):
            r = rows[i]; t = chess.Board(fens[i])
            melhor = r["linhas"][0] if r.get("linhas") else None
            x = _lance_txt(rows, fens, i)
            setas = [[r["uci"][:2], r["uci"][2:4], RUIM]]
            if melhor and melhor["uci"] != r["uci"]:
                x += " " + T("lv.preferia", m=_mlance(t, chess.Move.from_uci(melhor["uci"]), melhor["san"]))
                setas.append([melhor["uci"][:2], melhor["uci"][2:4], BOA])
            itens.append(dict(html=x + ".", marca=marca([], setas, fens[i], T("mk.antes", x=_numero(t) + r["move"]))))
        par += _grupo(T("lv.r_deslizes"), itens)
    if estrutura and not any(f["id"] in ("peoes", "debilidades") for f in lista): par.append(dict(rotulo=T("lv.r_mudou"), html=estrutura))
    par += _paragrafos_focos(lista)
    # no diagrama: o que os focos marcam nesta mesma posição (as marcas de outras posições aparecem ao clicar no comentário)
    daqui = [f["marca"] for f in lista if not f.get("itens") and not f["marca"]["fen"] and f["id"] not in ("material", "centro")]
    do_diagrama = marca([x for m_ in daqui for x in m_["casas"] if x[2] == "anel"][:10] or casas,
                        [x for m_ in daqui for x in m_["setas"]][:5])
    do_diagrama["casas"] = marca(do_diagrama["casas"] + _soltas_marcas(fim))["casas"]
    ult = rows[b - 1]["uci"]
    seq = _sequencia(T("lv.seq_trecho"), fens[a], [rows[i]["uci"] for i in range(a, b)])
    return dict(tipo=tipo, fase=fase, selo=T("fc.f_" + fase), titulo=titulo, fen=fim.fen(), setas=do_diagrama["setas"], casas=do_diagrama["casas"],
                ult=[ult[:2], ult[2:4]], legenda=[], figura=T("lv.fig_apos", x=_numero(chess.Board(fens[b - 1])) + rows[b - 1]["move"]),
                paragrafos=par, seqs=[seq] if seq else [], inicial=-1)


def _separa_linhas(html, r, fen):
    """Tira do texto do momento as frases que são variantes da engine: elas viram itens recuados, com as setas numeradas."""
    itens = []
    for chave, primeiro in (("pq.cont", (r.get("linhas") or [{}])[0].get("uci")), ("pq.resposta", r.get("uci"))):
        prefixo = T(chave, l="\x00").split("\x00")[0]
        m = re.search(re.escape(prefixo) + r".*?</b>[!?]*\.(?=\s|$)", html, flags=re.S)
        if not m or not primeiro: continue
        b = chess.Board(fen); mv = chess.Move.from_uci(primeiro)
        if mv not in b.legal_moves: continue
        nota = T("mk.depois", x=_numero(b) + b.san(mv)); b.push(mv)
        frase = m.group(0)
        itens.append(dict(rotulo=prefixo.strip().rstrip(":"), html=frase[len(prefixo):], item=True, lances=True,
                          cor=BOA if chave == "pq.cont" else RUIM, marca=da_linha(b.fen(), lances_citados(frase), BOA if chave == "pq.cont" else COR[b.turn], 3, nota)))
        html = (html[:m.start()] + html[m.end():]).replace("  ", " ").strip()
    return html, itens


def _frases_curtas(texto, limite):
    """As primeiras frases de um texto com marcações, sem cortar no meio, até cerca de `limite` caracteres visíveis."""
    out, n = [], 0
    for f in re.split(r"(?<=\.)\s+(?=[A-ZÀ-Ú<])", texto or ""):
        visivel = len(re.sub(r"<[^>]+>", "", f))
        if out and n + visivel > limite: break
        out.append(f); n += visivel
    return " ".join(out)


def _linha_momento(rows, fens, m, antes, tem_variante, fase, pensadas=()):
    i = m["i"]; r = rows[i]
    crit = r.get("critico")
    par = []
    if antes: par.append(dict(rotulo=T("lv.r_ate"), html=antes, lances=True))
    principal = []
    falha = (crit or {}).get("falha")
    if crit: principal.append(crit["texto"].replace(" " + falha["texto"], "") if falha else crit["texto"])
    if r.get("jogada_texto") and (not crit or (crit["tipo"] == "unico" and not crit.get("achou"))): principal.append(r["jogada_texto"])
    if not crit and i + 1 < len(rows) and r.get("engine_cp") is not None and rows[i + 1].get("engine_cp") is not None:
        principal.append(T("lv.aval_mudou", a=_aval(r), b=_aval(rows[i + 1])))
    variantes_no_texto = []
    if principal:
        texto, variantes_no_texto = _separa_linhas(" ".join(principal), r, m["fen"])
        alvos = [x[0] for x in citadas(texto)]
        mk = marca(m["casas"] + citadas(texto), m["setas"])
        melhor = (r.get("linhas") or [None])[0]
        if melhor: mk["setas"] = marca([], mk["setas"] + do_lance(m["fen"], melhor["uci"], BOA, alvos=alvos)["setas"])["setas"]
        par.append(dict(rotulo="", html=texto, marca=mk))
        # a continuação do melhor lance já aparece como linha da engine: não se escreve duas vezes
        par += [x for x in variantes_no_texto if not (m["variantes"] and x.get("cor") == BOA)]
    if falha:
        par.append(dict(rotulo=T("lv.r_se", s=falha["san"]), html=falha["texto"], item=True, lances=True, cor=RUIM,
                        marca=da_linha(m["fen"], falha["pv"], RUIM, 4, T("mk.antes", x=m["titulo"]))))
    if i in pensadas: par.append(_par_reflexao(rows, fens, i))
    # por que era difícil (motivos curtos da chance de acerto; as linhas da engine já aparecem abaixo)
    curtos = [x for x in (r.get("motivos") or "").split(" | ") if x and "<br>" not in x and "data-s=" not in x]
    if curtos: par.append(dict(rotulo=T("lv.r_dificuldade"), html=" ".join(curtos[:2])))
    lista = focos(rows, fens, fase, max(0, i - 4), i, 3)
    # um foco além do texto do momento: o mais relevante para esta posição (os golpes já estão no texto do momento)
    par += _paragrafos_focos([f for f in lista if f["id"] != "taticas"][:1 if tem_variante or crit else 2])
    a = max(0, i - MAX_PASSOS_ATE)
    seqs = [_sequencia(T("lv.seq_ate"), fens[a], [rows[k]["uci"] for k in range(a, i)])]
    base = 1 if seqs[0] else 0
    seqs += [_sequencia(v["titulo"], m["fen"], [p["uci"] for p in v["passos"]], v["cor"]) for v in m["variantes"]]
    seqs = [x for x in seqs if x]
    for n, v in enumerate([] if tem_variante else m["variantes"]):      # com diagrama de variante logo abaixo, as linhas ficam nele
        par.append(_item_variante(v["titulo"], v["notacao"], v["cor"], base + n, m["fen"], [p["uci"] for p in v["passos"]]))
    meta = f"{T('lv.aval')}: {m['aval']} · {T('lv.acerto')}: {m['acerto']}% ({m['faixa']})"
    # no diagrama: melhor lance e lance jogado, as peças citadas e as atacadas sem defesa suficiente
    tab = chess.Board(m["fen"])
    # as ameaças do melhor lance aparecem ao clicar no comentário; se o clique não acrescentaria nada ao diagrama,
    # ele mostra a resposta ao lance jogado
    casas_d = marca(m["casas"] + _soltas_marcas(tab))["casas"]
    setas_d = marca([], m["setas"])["setas"]
    principal = next((p for p in par if p.get("marca") and p["rotulo"] == "" and not p.get("item")), None)
    if principal:
        mk = principal["marca"]
        novo = any(x not in setas_d for x in mk["setas"]) or any(x not in casas_d for x in mk["casas"])
        jogada = m["variantes"][1] if len(m["variantes"]) > 1 else None
        if not novo and jogada and len(jogada["passos"]) > 1:
            depois = jogada["passos"][0]
            principal["marca"] = da_linha(depois["fen"], [q["uci"] for q in jogada["passos"][1:]], RUIM, 3, T("mk.depois", x=depois["rotulo"]))
        elif not novo and m["variantes"]:          # o lance jogado foi o melhor: o clique mostra a linha da engine
            linha = m["variantes"][0]
            principal["marca"] = da_linha(m["fen"], [q["uci"] for q in linha["passos"]], BOA, 3, T("mk.antes", x=linha["passos"][0]["rotulo"]))
    return dict(tipo="momento", i=i, fase=fase, selo=T("fc.f_" + fase) + " · " + m["selo"], titulo=m["titulo"], meta=meta, fen=m["fen"], setas=setas_d, casas=casas_d, ult=[],
                legenda=m["legenda"], figura=T("lv.fig_antes", x=m["titulo"]), paragrafos=par, seqs=seqs,
                inicial=len(seqs[0]["passos"]) - 1 if seqs and i > a else -1)


def _linha_manobra(rows, fens, x, fase, fim=False):
    """A manobra em dois blocos: antes de começar (a posição de partida com o caminho) e depois de concluída (o que ela conseguiu)."""
    seq = _sequencia(T("lv.seq_ate"), fens[x["ini"]], [rows[i]["uci"] for i in range(x["ini"], x["k"] + 1) if rows[i].get("uci")])
    n = x["k"] if fim else x["ini"]
    return dict(tipo="manobra", i=n, fase=fase, selo=T("fc.f_" + fase) + " · " + T("mn.selo"), titulo=T("mn.no_fim" if fim else "mn.no_inicio", t=x["titulo"]),
                meta="", fen=x["fen_fim" if fim else "fen"], setas=x["setas_fim" if fim else "setas"], casas=[[c, x["lado"], "tinta"] for c in x["casas"]], ult=[], legenda=[], figura=x["legenda_fig_fim" if fim else "legenda_fig"],
                paragrafos=[dict(rotulo=T("mn.rotulo"), html=x["html" if fim else "html_ini"], marca=x["marca_fim" if fim else "marca"])], seqs=[seq] if seq else [], inicial=-1, _fim=n)


def _cortada(ini, ucis):
    """A linha mostrada para no meio de uma troca (a conta de material dela teve de deixar uma captura de fora)."""
    t = ini.copy(); capturas = 0
    for u in ucis:
        mv = chess.Move.from_uci(u); capturas += t.is_capture(mv); t.push(mv)
    return capturas > sum(1 for p in _seq(ini, ucis, len(ucis))["passos"] if p["cap"])


def _linha_variante(rows, raws, fens, m):
    """A posição ao fim da linha que a engine indicava, com as ideias de cada passo."""
    i = m["i"]; r = rows[i]
    v = m["variantes"][0]
    ini = chess.Board(fens[i])
    melhor = raws[i]["linhas"][0]
    t = ini.copy(); ideias = []
    for p in v["passos"]:
        mv = chess.Move.from_uci(p["uci"])
        y = _ideias(t, mv)
        if y and len(ideias) < 3 and y[0][0] not in ("salva",):
            alvos = [x[0] for x in citadas(y[0][1])]
            ideias.append(dict(html=T("lv.ideia", m=_numero(t) + _mlance(t, mv), l=_lado(t.turn), f=_minusc(y[0][1])),
                               marca=do_lance(t.fen(), p["uci"], COR[t.turn], citadas(y[0][1]), T("mk.antes", x=_numero(t) + t.san(mv)), alvos)))
        t.push(mv)
    ucis = [q["uci"] for q in v["passos"]]
    desde = ini                      # se a linha começa retomando, o material conta desde antes da captura anterior
    if i > 0 and rows[i - 1].get("uci") and rows[i - 1]["uci"][2:4] == ucis[0][2:4]:
        anterior = chess.Board(fens[i - 1])
        if anterior.is_capture(chess.Move.from_uci(rows[i - 1]["uci"])) and ini.is_capture(chess.Move.from_uci(ucis[0])): desde = anterior
    pecas, saldo = _trocas(desde, t)
    estrutura, casas = _estrutura(ini, t)
    if _cortada(ini, ucis): pecas, saldo, estrutura, casas = "", "", "", []
    par = [_item_variante(T("lv.r_linha"), v["notacao"], v["cor"], 0, m["fen"], ucis)]
    par += _grupo(T("lv.r_ideias"), ideias)
    if (mn := na_linha(m["fen"], ucis, raws[i].get("tomada"))): par.append(dict(rotulo=T("mn.rotulo"), html=mn["html"], marca=mn["marca"]))
    corpo = " ".join(x for x in (pecas, saldo, estrutura) if x)
    if corpo: par.append(dict(rotulo=T("lv.r_muda"), html=corpo))
    for n, outra in enumerate(m["variantes"][1:], 1):
        par.append(_item_variante(outra["titulo"], outra["notacao"], outra["cor"], n, m["fen"], [q["uci"] for q in outra["passos"]]))
    fecho = T("lv.var_aval", a=_fmt_av(melhor["cp"], melhor["mate"]))
    if r.get("jogado_perda") and r["jogado_perda"] >= 5 and i + 1 < len(rows) and _aval(rows[i + 1]):
        fecho += " " + T("lv.var_jogado", m=r["move"], a=(r.get("critico") or {}).get("av_jogado") or _aval(rows[i + 1]))
    par.append(dict(rotulo=T("rel.avaliacao"), html=fecho))
    p = v["passos"][-1]
    seqs = [x for x in (_sequencia(o["titulo"], m["fen"], [q["uci"] for q in o["passos"]], o["cor"]) for o in m["variantes"]) if x]
    casas = marca(casas + _soltas_marcas(chess.Board(p["fen"])))["casas"]
    return dict(tipo="variante", seqs=seqs, inicial=-1, selo=T("lv.s_variante"), titulo=T("lv.t_variante", m=melhor["san"]), fen=p["fen"], setas=[], casas=casas,
                ult=[p["uci"][:2], p["uci"][2:4]], legenda=[], figura=T("lv.fig_apos", x=p["rotulo"]), paragrafos=par)


def _linha_final(rows, fens):
    """Partida encerrada numa posição ganha, mas sem mate no tabuleiro: o que foi entregue no último lance e as linhas que vencem."""
    n = len(rows) - 1
    if n < 1 or rows[n].get("uci") or not rows[n].get("linhas") or not rows[n - 1].get("uci"): return None
    b, melhor = chess.Board(fens[n]), rows[n]["linhas"][0]
    mate, cp = melhor.get("mate"), melhor.get("cp")
    if b.is_game_over() or (not mate and abs(cp or 0) < 300): return None
    vence = (mate or cp) > 0
    perde = not vence
    lado = lambda c: T("w.brancas" if c else "w.pretas")
    art = lambda pt: _ART_EN[pt] if lang() == "en" else _ART_PT[pt][0]
    antes = chess.Board(fens[n - 1]); ultimo = chess.Move.from_uci(rows[n - 1]["uci"])
    peca = antes.piece_type_at(ultimo.from_square)
    entregue = (antes.turn == vence and peca in (chess.QUEEN, chess.ROOK) and not antes.is_capture(ultimo)
                and any(m.to_square == ultimo.to_square for m in b.legal_moves))
    intro = []
    if entregue:
        intro.append(T("lv.fim_entrega", m=_lance_txt(rows, fens, n - 1), p=art(peca), l=lado(vence),
                       x=T("lv.fim_com_xeque") if b.is_check() else ""))
    legais = list(b.legal_moves)
    if b.turn == perde and len(legais) <= 3:
        txt = _junta([_numero(b) + _mlance(b, m) for m in legais])
        intro.append(T("lv.fim_unico" if len(legais) == 1 else "lv.fim_poucos", l=lado(perde), n=len(legais), m=txt))
    itens, seqs = [], []
    # quando quem perde é que joga, cada resposta tem a sua linha; senão basta a que vence
    for k, ln in enumerate(rows[n]["linhas"][:2 if b.turn == perde else 1]):
        ucis = ln.get("pv_uci") or [ln["uci"]]
        m1 = chess.Move.from_uci(ucis[0])
        primeiro = _numero(b) + b.san(m1)      # o título é texto puro: sem a marcação do lance
        if b.turn == vence: rotulo = T("lv.fim_linha")
        elif ln.get("mate"): rotulo = T("lv.fim_se_mate", m=primeiro, n=abs(ln["mate"]))
        else: rotulo = T("lv.fim_se", m=primeiro, a=_fmt_av(ln.get("cp"), None))
        cor = "#2563eb" if not k else "#7c3aed"
        itens.append(_item_variante(rotulo, _notacao(b, ucis, 12), cor, len(seqs), fens[n], ucis))
        s = _sequencia(rotulo, fens[n], ucis, cor)
        if s: seqs.append(s)
        if entregue:
            t = b.copy()
            for u in ucis:
                m = chess.Move.from_uci(u)
                alvo = t.piece_type_at(m.to_square)
                if t.turn == vence and alvo == chess.QUEEN:
                    itens.append(dict(rotulo="", item=True, marca=None,
                                      html=T("lv.fim_toma", l=lado(vence), p=art(chess.QUEEN), o=lado(perde), m=_numero(t) + _mlance(t, m))))
                    break
                t.push(m)
    if not itens: return None
    par = [dict(rotulo="", html=" ".join(intro), marca=None)] if intro else []
    return dict(tipo="variante", seqs=seqs, inicial=-1, selo=T("lv.s_final"), titulo=T("lv.t_final", l=lado(vence)), fen=fens[n], setas=[], casas=[],
                ult=[rows[n - 1]["uci"][:2], rows[n - 1]["uci"][2:4]], legenda=[], figura=T("lv.fig_apos", x=_numero(antes) + rows[n - 1]["move"]),
                paragrafos=par + itens)


def _sem_repeticao(linhas):
    """Tira o foco que repete o que um dos dois blocos anteriores já disse (mesmo tema, quase o mesmo texto)."""
    recentes = []
    for l in linhas:
        meus, ficam = [], []
        for p in l["paragrafos"]:
            if not p.get("foco"): ficam.append(p); continue
            palavras = set(re.sub(r"<[^>]+>|\d+", " ", p["html"]).split())
            repetido = any(f == p["foco"] and len(palavras & w) >= 0.8 * max(len(palavras), len(w)) for bloco in recentes[-2:] for f, w in bloco)
            meus.append((p["foco"], palavras))
            if not repetido: ficam.append(p)
        recentes.append(meus); l["paragrafos"] = ficam
    return linhas


def montar_livro(rows, raws, fens, momentos, fim_teoria, abertura, encerrada=True):
    """-> lista de linhas (diagrama + texto), na ordem da partida, com os trechos cortados nas mudanças de fase."""
    jogados = sum(1 for r in rows if r.get("move"))
    pensadas = reflexoes(rows)
    lista = fases(rows, fens, fim_teoria)
    linhas = []
    ini = 0
    if lista and jogados:
        k = min(lista[0][2], momentos[0]["i"] if momentos else jogados)
        while k < jogados and _retoma_anterior(rows, fens, k) and not (momentos and momentos[0]["i"] == k): k += 1
        if k >= 4:
            titulo = abertura["titulo"] if abertura else T("fc.f_abertura")
            linhas.append(dict(_linha_trecho(rows, fens, 0, k, titulo, "abertura", "abertura", abertura["texto"] if abertura else "", pensadas), _fim=k - 1))
            ini = k
    com_variante = [m for m in momentos if m["variantes"] and (rows[m["i"]].get("jogado_perda") or 0) >= 10]
    com_variante = {m["i"] for m in sorted(com_variante, key=lambda m: -rows[m["i"]]["jogado_perda"])[:MAX_VARIANTES]}

    def blocos(a, b):
        """Divide [a, b) nas fronteiras das fases; pedaços curtos juntam-se ao vizinho."""
        pedacos = [[fase, max(a, x), min(b, y)] for fase, x, y in lista if min(b, y) > max(a, x)]
        k = 0
        while len(pedacos) > 1 and k < len(pedacos):
            if pedacos[k][2] - pedacos[k][1] < MIN_TRECHO:
                viz = k - 1 if k else 1
                pedacos[viz][1] = min(pedacos[viz][1], pedacos[k][1]); pedacos[viz][2] = max(pedacos[viz][2], pedacos[k][2])
                pedacos.pop(k); k = 0
            else: k += 1
        return pedacos

    def trechos(a, b, ultimo=False):
        cortes = []                                        # (fase, início, fim) de todos os trechos
        for fase, x0, y0 in blocos(a, b):
            partes = max(1, -(-(y0 - x0) // MAX_TRECHO))
            pontos_ = [x0 + round((y0 - x0) * k / partes) for k in range(partes + 1)]
            cortes += [[fase, pontos_[k], pontos_[k + 1]] for k in range(partes)]
        for k in range(len(cortes) - 1):                   # nenhum corte entre uma captura e a retomada
            y = cortes[k][2]
            while y < cortes[k + 1][2] and _retoma_anterior(rows, fens, y): y += 1
            cortes[k][2] = cortes[k + 1][1] = y
        cortes = [c for c in cortes if c[2] > c[1]]
        for n_t, (fase, x, y) in enumerate(cortes):
            n1, n2 = chess.Board(fens[x]).fullmove_number, chess.Board(fens[y - 1]).fullmove_number
            titulo = T("lv.t_lances", a=n1, b=n2) if n1 != n2 else T("lv.t_lance", a=n1)
            if ultimo and n_t == len(cortes) - 1: titulo = T("lv.t_desfecho", t=titulo)
            linhas.append(dict(_linha_trecho(rows, fens, x, y, titulo, fase, pensadas=pensadas), _fim=y - 1))

    for m in momentos:
        i = m["i"]; antes = ""
        if i - ini >= MIN_TRECHO: trechos(ini, i)
        elif i > ini: antes = _notacao_jogo(rows, fens, ini, i)
        linhas.append(dict(_linha_momento(rows, fens, m, antes, i in com_variante, fase_de(lista, i), pensadas), _fim=i))
        if i in com_variante:
            v = _linha_variante(rows, raws, fens, m); v["fase"] = fase_de(lista, i); v["_fim"] = i; linhas.append(v)
        ini = max(ini, i + 1 if rows[i].get("move") else i)
    if jogados > ini: trechos(ini, jogados, ultimo=encerrada)     # análise pela metade ou partida em curso: ainda não é o desfecho
    for x in manobras(rows, raws, fens):                     # entram antes do bloco que conta o primeiro passo
        n = next((n for n, l in enumerate(linhas) if l["_fim"] >= x["ini"]), len(linhas))
        linhas.insert(n, _linha_manobra(rows, fens, x, fase_de(lista, x["ini"])))
        n = next((n for n, l in enumerate(linhas) if l["_fim"] >= x["k"] and l["tipo"] != "manobra"), len(linhas) - 1)
        while n + 1 < len(linhas) and linhas[n + 1]["_fim"] == linhas[n]["_fim"]: n += 1       # depois da variante daquele momento
        linhas.insert(n + 1, _linha_manobra(rows, fens, x, fase_de(lista, x["k"]), fim=True))
    if encerrada and (fim := _linha_final(rows, fens)):
        fim["fase"] = fase_de(lista, len(rows) - 1); fim["_fim"] = len(rows) - 1; linhas.append(fim)
    return [_completa_marcas(l) for l in _sem_repeticao(linhas)]


def fio_da_partida(rows, fens, momentos, abertura):
    """A partida em poucas linhas: a abertura e cada momento decisivo."""
    out = []
    if abertura: out.append(T("lv.fio_abertura", a=abertura["titulo"]))
    for m in momentos:
        i = m["i"]; r = rows[i]; crit = r.get("critico")
        quem = _lado(r["side"] == "B")
        x = _lance_txt(rows, fens, i) if r.get("move") else m["titulo"]
        if crit and crit["tipo"] == "virada" and i + 1 < len(rows):
            out.append(T("lv.fio_virada", x=x, de=T(f"mc.e{estado(r['engine_brancas'])}"), para=T(f"mc.e{estado(rows[i + 1]['engine_brancas'])}")))
        elif crit:
            out.append(T("lv.fio_achou" if crit.get("achou") else "lv.fio_unico", x=x, l=quem))
        elif r.get("jogada_classe"):
            out.append(T("lv.fio_outro", x=x, l=quem, c=r["jogada_classe"].lower()))
    return out

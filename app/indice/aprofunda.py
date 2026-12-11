"""Cálculo mais fundo da posição em que a pessoa parou (ou, ao vivo, enquanto se espera o próximo lance).

A posição olhada e a anterior (de onde vem a nota do último lance) são recalculadas de PASSO em PASSO de profundidade,
até o máximo. Este módulo só decide o que calcular; quem fala com a engine é o server.py (ou o webserver.py, online).
"""
PASSO = 2
ESPERA = 3.0      # segundos parado na mesma posição antes de começar


def proxima(raws, pos, base, maximo):
    """-> (índice, profundidade) do próximo cálculo, ou None se não há o que fazer. `base`: profundidade da análise."""
    ks = [k for k in (pos, pos - 1) if 0 <= k < len(raws) and not raws[k].get("terminal")]
    ks = [k for k in ks if raws[k].get("prof", base) + PASSO <= maximo]
    if not ks: return None
    k = min(ks, key=lambda k: raws[k].get("prof", base))      # no empate, a posição olhada vem primeiro
    return k, raws[k].get("prof", base) + PASSO


def pendente(job, maximo):
    """Há um cálculo extra em andamento ou por fazer? (a tela continua pedindo atualizações enquanto houver)"""
    foco = job.get("foco")
    return bool(foco and not job.get("fundo_erro") and proxima(job.get("raws") or [], foco[0], int(job["depth"]), maximo))

"""Alertas de oportunidade do Painel de Mercado (Maestro 4.0).

Calculados uma vez por competência, na rotina do GitHub, a partir dos mesmos dados que vão no
data.json.gz. O Maestro guarda os alertas no banco ao receber o arquivo e mostra a cada corretora
os da região de atuação dela (Painel de Mercado e "Para hoje" no Início).

Regras (todas com dado real; quando falta o dado, o alerta NÃO é gerado — nunca estimamos):

  alta       estado cresceu em beneficiários bem acima do Brasil
  pme        planos coletivos empresariais cresceram bem acima do total do estado
  espaco     pouca gente com plano, estado crescendo e renda perto ou acima da média do Brasil
  troca      operadora com reclamações altas (IGR no pior quarto) perdeu beneficiários no estado
  operadora  operadora com reclamações fora do pior quarto ganhou muitos beneficiários no estado
  municipio  município cresceu bem acima do próprio estado

"peso" ordena os alertas (o Início mostra os 2 de maior peso da região da corretora): é o
logaritmo do número de pessoas envolvidas (beneficiários ganhos ou perdidos em 12 meses),
ajustado pelo tipo. Só serve para ordenar.
"""
import math
from collections import defaultdict

UF_NOME = {"AC": "Acre", "AL": "Alagoas", "AM": "Amazonas", "AP": "Amapá", "BA": "Bahia", "CE": "Ceará",
           "DF": "Distrito Federal", "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão",
           "MG": "Minas Gerais", "MS": "Mato Grosso do Sul", "MT": "Mato Grosso", "PA": "Pará",
           "PB": "Paraíba", "PE": "Pernambuco", "PI": "Piauí", "PR": "Paraná", "RJ": "Rio de Janeiro",
           "RN": "Rio Grande do Norte", "RO": "Rondônia", "RR": "Roraima", "RS": "Rio Grande do Sul",
           "SC": "Santa Catarina", "SE": "Sergipe", "SP": "São Paulo", "TO": "Tocantins"}
# preposição certa para cada estado ("no DF", "em Goiás", "na Bahia")
UF_EM = {"AC": "no", "AL": "em", "AM": "no", "AP": "no", "BA": "na", "CE": "no", "DF": "no", "ES": "no",
         "GO": "em", "MA": "no", "MG": "em", "MS": "em", "MT": "em", "PA": "no", "PB": "na", "PE": "em",
         "PI": "no", "PR": "no", "RJ": "no", "RN": "no", "RO": "em", "RR": "em", "RS": "no", "SC": "em",
         "SE": "em", "SP": "em", "TO": "no"}
EMPRESARIAL = 1  # índice de "Coletivo empresarial" em CONTRS do ans_update.py

LIMITE = {"alta": 6, "pme": 6, "espaco": 6, "troca": 10, "operadora": 10, "municipio": 27}
POR_UF = {"troca": 2, "operadora": 2, "municipio": 2}
FATOR = {"troca": 1.2, "alta": 1.0, "pme": 1.0, "municipio": 0.9, "espaco": 0.9, "operadora": 0.8}


def pct(x, casas=1):
    s = f"{x:.{casas}f}".replace(".", ",")
    return ("0" if s in ("-0", "-0,0") else s) + "%"


def pessoas(n):
    if n >= 1_000_000:
        v = f"{n / 1e6:.1f}".replace(".", ",").replace(",0", "")
        return v + (" milhão" if v == "1" else " milhões")
    if n >= 1000:
        return f"{round(n / 1000):d} mil"
    return f"{n:d}"


def vezes(a, b):
    """'2,5× a média do Brasil' só quando a comparação faz sentido (base positiva)."""
    if b <= 0.5:
        return ""
    return f", {f'{a / b:.1f}'.replace('.', ',')}× a média do Brasil"


def em(uf):
    return f"{UF_EM[uf]} {UF_NOME[uf]}" if UF_EM[uf] != "em" else f"em {UF_NOME[uf]}"


def nome_op(ops, cd):
    """Razão social da ANS (em maiúsculas) em forma legível: 'UNIMED DE GOIÂNIA S/A' -> 'Unimed de Goiânia S/A'."""
    n = str((ops.get(cd) or {}).get("n") or cd)
    lig = {"DE", "DA", "DO", "DOS", "DAS", "E"}
    return " ".join(p.lower() if p in lig else p if not p.isalpha() else p.capitalize() for p in n.split())


def cresc(agora, antes):
    return (agora / antes - 1) * 100 if antes else None


def gerar(meses, series, ops, muni, mhist, igr, cob, renda):
    """Devolve a lista de alertas da competência (ordenada por peso, maior primeiro)."""
    if not meses or len(meses) < 2:
        return []
    ult, pri = len(meses) - 1, 0
    uf_t = defaultdict(lambda: [0, 0])      # uf -> [12 meses antes, agora]
    uf_e = defaultdict(lambda: [0, 0])      # só empresarial
    op_uf = defaultdict(lambda: [0, 0])     # (uf, operadora)
    lidos = defaultdict(set)                # uf -> meses presentes
    for mi, uf, cd, ci, q in series:
        lidos[uf].add(mi)
        if mi not in (pri, ult):
            continue
        k = 0 if mi == pri else 1
        uf_t[uf][k] += q
        op_uf[(uf, cd)][k] += q
        if ci == EMPRESARIAL:
            uf_e[uf][k] += q
    ufs = [u for u in UF_NOME if pri in lidos[u] and ult in lidos[u] and uf_t[u][0] > 0]
    if not ufs:
        return []
    br0, br1 = sum(uf_t[u][0] for u in ufs), sum(uf_t[u][1] for u in ufs)
    g_br = cresc(br1, br0)
    g_uf = {u: cresc(uf_t[u][1], uf_t[u][0]) for u in ufs}
    out = []

    def add(tipo, uf, chave, titulo, texto, acao, envolvidos, op=None, mun=None):
        out.append({"id": f"{tipo}-{uf}-{chave}" if chave else f"{tipo}-{uf}", "tipo": tipo, "uf": uf,
                    "op": op, "mun": mun, "titulo": titulo, "texto": texto, "acao": acao,
                    "peso": round(math.log10(max(envolvidos, 10)) * FATOR[tipo], 3)})

    # alta: estado cresceu bem acima do Brasil
    for u in ufs:
        g = g_uf[u]
        if uf_t[u][0] >= 20_000 and g >= 1 and g >= max(2 * g_br, g_br + 2):
            add("alta", u, None, f"{UF_NOME[u]} cresceu {pct(g)} em 12 meses{vezes(g, g_br)}",
                f"Mais gente contratando plano {em(u)}: {pessoas(uf_t[u][1] - uf_t[u][0])} beneficiários a mais "
                f"que há um ano. Mercado aquecido responde melhor a anúncio.",
                f"Aumentar o investimento em anúncios {em(u)} neste mês.", uf_t[u][1] - uf_t[u][0])

    # pme: empresarial cresce mais que o total do estado
    for u in ufs:
        e0, e1 = uf_e[u]
        ge = cresc(e1, e0)
        if e0 >= 10_000 and ge is not None and ge >= 3 and ge >= g_uf[u] + 2:
            add("pme", u, None, f"Planos empresariais cresceram {pct(ge)} {em(u)}",
                f"O empresarial cresce mais que o total do estado ({pct(g_uf[u])}): empresas estão contratando. "
                f"Plano PME a partir de 2 vidas costuma custar menos que o individual.",
                f"Anúncio para empresas e MEI com CNPJ ativo {em(u)}.", e1 - e0)

    # espaco: pouca gente com plano, crescendo, renda perto da média
    rb = (renda or {}).get("brasil")
    for u in ufs:
        c = ((cob or {}).get("ufs") or {}).get(u) or {}
        pop, med = c.get("pop"), c.get("med")
        ru = ((renda or {}).get("ufs") or {}).get(u)
        if not (pop and med and rb and ru):
            continue
        pen = med / pop * 100
        if pen <= 20 and g_uf[u] >= max(g_br, 1) and ru >= 0.85 * rb:
            sem = pop - med
            add("espaco", u, None, f"{UF_NOME[u]}: {pessoas(sem)} sem plano e renda {'acima' if ru > 1.05 * rb else 'perto'} da média do Brasil",
                f"Só {pct(pen)} da população tem plano médico, e o estado cresceu {pct(g_uf[u])} em 12 meses. "
                f"Há espaço para quem chegar primeiro.",
                f"Avaliar abrir atendimento e anúncios {em(u)}.", uf_t[u][1] - uf_t[u][0])

    # troca e operadora: dependem do IGR (reclamações); sem IGR não há alerta
    vals = sorted(v["i12"] for v in (igr or {}).values() if isinstance(v, dict) and v.get("i12") is not None)
    corte = vals[int(len(vals) * 0.75)] if len(vals) >= 8 else None
    if corte is not None:
        for (u, cd), (q0, q1) in op_uf.items():
            if u not in ufs or q0 < 10_000:
                continue
            i = (igr.get(cd) or {}).get("i12")
            if i is None:
                continue
            g = cresc(q1, q0)
            nome = nome_op(ops, cd)
            if i >= corte and g <= -3 and q0 - q1 >= 1000:
                add("troca", u, cd, f"{nome} perdeu {pct(-g)} dos beneficiários {em(u)}",
                    f"A operadora está entre as de mais reclamações na ANS (IGR alto) e perdeu {pessoas(q0 - q1)} "
                    f"beneficiários no estado. Clientes insatisfeitos tendem a trocar, e a portabilidade de carências facilita.",
                    f"Campanha de troca de plano sem nova carência, para quem tem {nome}.", q0 - q1, op=cd)
            elif i < corte and g >= 10 and q1 - q0 >= 2000:
                add("operadora", u, cd, f"{nome} cresceu {pct(g)} {em(u)}",
                    f"A operadora ganhou {pessoas(q1 - q0)} beneficiários no estado em 12 meses, com reclamações "
                    f"abaixo das piores do setor. Bom produto para oferecer.",
                    f"Destacar {nome} nas cotações e nos anúncios {em(u)}.", q1 - q0, op=cd)

    # municipio: cresceu bem acima do próprio estado
    hist = (mhist or {}).get("hist") or {}
    nomes = {}
    for uf, cm, nm, cd, q in muni:
        nomes[str(cm)] = (uf, nm)
    for cm, h in hist.items():
        if cm not in nomes or len(h) != len(meses):
            continue
        u, nm = nomes[cm]
        q0, q1 = h[pri], h[ult]
        if u not in ufs or not q0 or q1 is None or q1 < 5000:
            continue
        g = cresc(q1, q0)
        if g >= 5 and g >= max(2 * g_uf[u], g_uf[u] + 5):
            add("municipio", u, cm, f"{nm} ({u}) cresceu {pct(g)} em beneficiários",
                f"O estado cresceu {pct(g_uf[u])} no mesmo período. Cidade em expansão: "
                f"{pessoas(q1 - q0)} beneficiários a mais em 12 meses.",
                f"Incluir {nm} no público dos anúncios.", q1 - q0, mun=cm)

    # limites: os de maior peso de cada tipo (e por estado, quando aplicável)
    out.sort(key=lambda a: -a["peso"])
    final, n_tipo, n_uf = [], defaultdict(int), defaultdict(int)
    for a in out:
        t = a["tipo"]
        if n_tipo[t] >= LIMITE[t] or (t in POR_UF and n_uf[(t, a["uf"])] >= POR_UF[t]):
            continue
        n_tipo[t] += 1
        n_uf[(t, a["uf"])] += 1
        final.append(a)
    return final

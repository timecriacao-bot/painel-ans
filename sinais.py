#!/usr/bin/env python3
"""
Maestro 5.21 · Sinais do mês (rotina do GitHub)

Gera o sinais.json.gz com os dados que saem ANTES da ANS:
  - Novo Caged (Ministério do Trabalho): saldo de emprego formal por UF e município (puxa o plano empresarial);
  - Empresas abertas (Receita Federal, CNPJ): matrizes abertas por UF e município (cliente PME em potencial);
  - teste (opcional, --teste): cruza 24 meses de cada sinal com os beneficiários de planos coletivos empresariais
    da ANS por UF e diz se o sinal antecipa a ANS. Sinal que não antecipa fica só como contexto no painel.

A busca no Google (Trends) NÃO passa por aqui: entra no Maestro pela API oficial ou pelo arquivo de contingência.

Uso:
  pip install pandas py7zr
  python sinais.py                 # últimos 15 meses de Caged e as empresas abertas (rotina mensal)
  python sinais.py --teste         # + o teste de 24 meses contra a ANS (demora: baixa 27 meses da ANS)
  python sinais.py --inspect       # mostra as pastas e colunas encontradas nas fontes
  python sinais.py --demo          # dados FICTÍCIOS (o Maestro recusa: serve só para testar o formato)

Nada é estimado: sem o dado, a chave fica de fora e o painel mostra "—".
"""
import argparse
import ftplib
import gzip
import io
import json
import re
import sys
import time
import unicodedata
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
UA = {"User-Agent": "ramo-maestro-sinais/1.0"}
FORMATO = "sinais-1"

UF_COD = {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA", "22": "PI", "23": "CE",
          "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES", "33": "RJ", "35": "SP",
          "41": "PR", "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF"}
UFS = sorted(UF_COD.values())

CAGED_FTP = "ftp.mtps.gov.br"
CAGED_DIR = "/pdet/microdados/NOVO CAGED"
CNPJ_BASE = "https://arquivos.receitafederal.gov.br/dados/cnpj/dados_abertos_cnpj/"
IBGE_MUN = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"


# ---------------------------------------------------------------- utilidades
def norm(s):
    """Sem acento, minúsculas, só letras e números: 'competênciamov' -> 'competenciamov'."""
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def month_shift(ym, k):
    t = int(ym[:4]) * 12 + int(ym[4:]) - 1 + k
    return f"{t // 12}{t % 12 + 1:02d}"


def http_get(url, tries=3, timeout=300):
    for i in range(tries):
        try:
            with urlopen(Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception:  # noqa
            if i == tries - 1:
                raise
            time.sleep(3 * (i + 1))


def cached(dest, baixar):
    dest = Path(dest)
    if dest.exists() and dest.stat().st_size > 0:
        return dest.read_bytes()
    dest.parent.mkdir(parents=True, exist_ok=True)
    b = baixar()
    dest.write_bytes(b)
    return b


def janela(meses, fim):
    """Os 3 meses que terminam em `fim` e os mesmos 3 meses do ano anterior."""
    a = [month_shift(fim, -i) for i in range(3)]
    return set(a), {month_shift(m, -12) for m in a}


# ---------------------------------------------------------------- Novo Caged
def caged_ler_txt(fobj, sinal=1):
    """Lê um TXT do Novo Caged (separado por ';', com cabeçalho) e devolve {(competencia, uf, mun): saldo}.

    Colunas usadas (cabeçalho normalizado): competenciamov, uf, municipio, saldomovimentacao.
    `sinal` = -1 para o arquivo de exclusões (CAGEDEXC)."""
    out = defaultdict(int)
    txt = io.TextIOWrapper(fobj, encoding="utf-8", errors="replace", newline="")
    cab = [norm(c) for c in txt.readline().rstrip("\r\n").split(";")]
    try:
        i_comp, i_uf, i_mun, i_saldo = (cab.index(c) for c in ("competenciamov", "uf", "municipio", "saldomovimentacao"))
    except ValueError:
        raise RuntimeError(f"Caged: colunas esperadas não encontradas no cabeçalho {cab[:12]}")
    for linha in txt:
        p = linha.rstrip("\r\n").split(";")
        if len(p) <= max(i_comp, i_uf, i_mun, i_saldo):
            continue
        uf = UF_COD.get(p[i_uf].strip())
        comp = p[i_comp].strip()
        if not uf or not re.fullmatch(r"\d{6}", comp):
            continue
        try:
            s = int(float(p[i_saldo].replace(",", ".")))
        except ValueError:
            continue
        mun = re.sub(r"\D", "", p[i_mun])[:6]
        out[(comp, uf, mun)] += sinal * s
    return out


def caged_baixar(nome, ano_mes):
    """Baixa CAGEDMOV/CAGEDFOR/CAGEDEXC de um mês pelo FTP (com cache)."""
    def baixar():
        buf = io.BytesIO()
        with ftplib.FTP(CAGED_FTP, timeout=600, encoding="latin-1") as f:
            f.login()
            f.cwd(f"{CAGED_DIR}/{ano_mes[:4]}/{ano_mes}")
            f.retrbinary(f"RETR {nome}{ano_mes}.7z", buf.write)
        return buf.getvalue()
    return cached(CACHE / f"caged_{nome}{ano_mes}.7z", baixar)


def caged_meses_disponiveis():
    with ftplib.FTP(CAGED_FTP, timeout=120, encoding="latin-1") as f:
        f.login()
        anos = [a for a in f.nlst(CAGED_DIR) if re.search(r"/\d{4}$", a)]
        meses = []
        for a in sorted(anos)[-3:]:
            meses += [re.search(r"(\d{6})$", m).group(1) for m in f.nlst(a) if re.search(r"/\d{6}$", m)]
    return sorted(meses)


def caged_7z_somar(b7z, sinal, total):
    import tempfile
    import py7zr  # só a rotina real precisa
    with tempfile.TemporaryDirectory() as tmp, py7zr.SevenZipFile(io.BytesIO(b7z), "r") as z:
        z.extractall(path=tmp)
        for arq in sorted(Path(tmp).rglob("*")):
            if arq.is_file() and arq.suffix.lower() == ".txt":
                with open(arq, "rb") as f:
                    for k, v in caged_ler_txt(f, sinal).items():
                        total[k] += v


def build_caged(n_meses=15):
    """Saldo por competência, UF e município. Usa o mês publicado (MOV), as declarações fora do prazo (FOR) dos meses
    seguintes e as exclusões (EXC), sempre pela competência do movimento."""
    disp = caged_meses_disponiveis()
    if not disp:
        raise RuntimeError("Caged: nenhum mês encontrado no FTP")
    fim = disp[-1]
    meses = [month_shift(fim, -i) for i in range(n_meses)][::-1]
    total = defaultdict(int)
    for m in meses:
        if m not in disp:
            print(f"AVISO: Caged {m} não está no FTP", flush=True)
            continue
        for nome, sinal in (("CAGEDMOV", 1), ("CAGEDFOR", 1), ("CAGEDEXC", -1)):
            try:
                caged_7z_somar(caged_baixar(nome, m), sinal, total)
                print(f"Caged {nome}{m} ok", flush=True)
            except ftplib.error_perm:
                if nome == "CAGEDMOV":
                    raise
    return caged_resumir(total, meses)


def caged_resumir(total, meses):
    fim = meses[-1]
    a3, a3a = janela(meses, fim)
    ufs = {u: {"s3": 0, "s3a": 0, "m": [0] * len(meses)} for u in UFS}
    mun = defaultdict(lambda: [0, 0])
    tem_ano_ant = all(m in meses for m in a3a)
    for (comp, uf, cm), s in total.items():
        if comp not in meses:
            continue
        ufs[uf]["m"][meses.index(comp)] += s
        if comp in a3:
            ufs[uf]["s3"] += s
            if cm:
                mun[cm][0] += s
        elif comp in a3a:
            ufs[uf]["s3a"] += s
            if cm:
                mun[cm][1] += s
    if not tem_ano_ant:  # sem o ano anterior não há comparação: não inventa
        for u in ufs.values():
            u["s3a"] = None
        mun = {k: [v[0], None] for k, v in mun.items()}
    return {"competencia": fim, "meses": meses, "ufs": ufs, "mun": dict(mun)}


# ---------------------------------------------------------------- Empresas abertas (CNPJ)
def ibge_municipios():
    """(UF, nome normalizado) -> código IBGE de 6 dígitos (o mesmo das outras fontes)."""
    d = json.loads(http_get(IBGE_MUN))
    out = {}
    for m in d:
        try:
            uf = m["microrregiao"]["mesorregiao"]["UF"]["sigla"]
        except (KeyError, TypeError):
            uf = (((m.get("regiao-imediata") or {}).get("regiao-intermediaria") or {}).get("UF") or {}).get("sigla")
        if uf:
            out[(uf, norm(m["nome"]))] = str(m["id"])[:6]
    return out


def cnpj_ultima_pasta():
    html = http_get(CNPJ_BASE).decode("utf-8", "ignore")
    pastas = sorted(set(re.findall(r'href="(\d{4}-\d{2})/?"', html)))
    if not pastas:
        raise RuntimeError("CNPJ: nenhuma pasta AAAA-MM encontrada")
    return pastas[-1]


def cnpj_municipios_receita(pasta):
    zb = cached(CACHE / f"cnpj_{pasta}_Municipios.zip", lambda: http_get(f"{CNPJ_BASE}{pasta}/Municipios.zip"))
    with zipfile.ZipFile(io.BytesIO(zb)) as z:
        txt = z.read(z.namelist()[0]).decode("latin-1")
    out = {}
    for linha in txt.splitlines():
        p = [c.strip().strip('"') for c in linha.split(";")]
        if len(p) >= 2 and p[0].isdigit():
            out[p[0]] = p[1]
    return out


def cnpj_ler_estab(fobj, meses, rec_mun, ibge, total):
    """Conta matrizes (identificador 1) por mês de início de atividade, UF e município (código IBGE).

    Arquivo Estabelecimentos da Receita: sem cabeçalho, ';', latin-1. Índices: 3 matriz/filial, 10 data de início
    (AAAAMMDD), 19 UF, 20 município (código da Receita)."""
    alvo = set(meses)
    txt = io.TextIOWrapper(fobj, encoding="latin-1", errors="replace", newline="")
    for linha in txt:
        p = linha.split(";")
        if len(p) < 21:
            continue
        if p[3].strip('"') != "1":
            continue
        ini = p[10].strip('"')[:6]
        if ini not in alvo:
            continue
        uf = p[19].strip('"')
        if uf not in UFS:
            continue
        nome = rec_mun.get(p[20].strip('"'))
        cm = ibge.get((uf, norm(nome))) if nome else None
        total[(ini, uf, cm or "")] += 1


def build_cnpj(meses):
    pasta = cnpj_ultima_pasta()
    rec_mun = cnpj_municipios_receita(pasta)
    ibge = ibge_municipios()
    total = defaultdict(int)
    for i in range(10):
        nome = f"Estabelecimentos{i}.zip"
        zb = cached(CACHE / f"cnpj_{pasta}_{nome}", lambda: http_get(f"{CNPJ_BASE}{pasta}/{nome}", timeout=1800))
        with zipfile.ZipFile(io.BytesIO(zb)) as z:
            for arq in z.namelist():
                with z.open(arq) as f:
                    cnpj_ler_estab(f, meses, rec_mun, ibge, total)
        print(f"CNPJ {nome} ok", flush=True)
    r = cnpj_resumir(total, meses)
    r["base"] = pasta
    return r


def cnpj_resumir(total, meses):
    """A base da Receita sai no começo do mês: o mês corrente fica incompleto e o último fechado é o anterior."""
    fim = meses[-1]
    a3, a3a = janela(meses, fim)
    ufs = {u: {"a3": 0, "a3a": 0, "m": [0] * len(meses)} for u in UFS}
    mun = defaultdict(lambda: [0, 0])
    sem_mun = 0
    for (ini, uf, cm), n in total.items():
        if ini not in meses:
            continue
        ufs[uf]["m"][meses.index(ini)] += n
        k = 0 if ini in a3 else (1 if ini in a3a else None)
        if k is None:
            continue
        ufs[uf]["a3" if k == 0 else "a3a"] += n
        if cm:
            mun[cm][k] += n
        else:
            sem_mun += n
    return {"competencia": fim, "meses": meses, "ufs": ufs, "mun": dict(mun), "sem_municipio": sem_mun}


# ---------------------------------------------------------------- teste de 24 meses contra a ANS
def correlacao(a, b):
    n = len(a)
    if n < 6:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va == 0 or vb == 0:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5


def testar_sinal(sinal_uf, ans_uf, max_lag=3):
    """Para cada UF: correlação entre o sinal do mês t e a variação de beneficiários empresariais da ANS no mês t+lag.
    O sinal ANTECIPA a ANS se o melhor atraso é de 1 mês ou mais, a correlação mediana nesse atraso é ≥ 0,30 e em
    pelo menos 60% das UFs ela é positiva. Devolve o resumo (vai para o painel) e o detalhe por UF."""
    por_lag = {lag: [] for lag in range(max_lag + 1)}
    det = {}
    for uf, s in sinal_uf.items():
        a = ans_uf.get(uf)
        if not a:
            continue
        dif = [None] + [a[i] - a[i - 1] if a[i] is not None and a[i - 1] is not None else None for i in range(1, len(a))]
        det[uf] = {}
        for lag in range(max_lag + 1):
            pares = [(s[i], dif[i + lag]) for i in range(len(s)) if i + lag < len(dif) and s[i] is not None and dif[i + lag] is not None]
            c = correlacao([p[0] for p in pares], [p[1] for p in pares])
            if c is not None:
                por_lag[lag].append(c)
                det[uf][lag] = round(c, 2)
    med = {}
    for lag, cs in por_lag.items():
        if cs:
            cs = sorted(cs)
            med[lag] = (cs[len(cs) // 2], sum(c > 0 for c in cs) / len(cs), len(cs))
    if not med:
        return {"antecipa": None, "motivo": "sem dados suficientes"}, det
    lag, (c, pos, n) = max(med.items(), key=lambda kv: kv[1][0])
    antecipa = lag >= 1 and c >= 0.30 and pos >= 0.60
    return {"antecipa": antecipa, "meses": lag, "corr": round(c, 2), "ufs_positivas": round(pos, 2), "ufs": n,
            "regra": "atraso >= 1 mes, correlacao mediana >= 0,30 e positiva em >= 60% das UFs"}, det


def ans_empresarial_por_uf(n_meses):
    """Beneficiários de planos coletivos empresariais (assistência médica) por UF e mês, pela rotina da ANS."""
    import ans_update  # mesma pasta
    wanted, series, _ops, _muni, _mm = ans_update.build_benef(n_meses, UFS)
    out = {u: [None] * len(wanted) for u in UFS}
    emp = ans_update.CONTRS.index("Coletivo empresarial")
    for mi, uf, _cd, ct, q in series:
        if ct == emp:
            out[uf][mi] = (out[uf][mi] or 0) + q
    return wanted, out


def alinhar(meses_sinal, serie, meses_ans):
    idx = {m: i for i, m in enumerate(meses_sinal)}
    return [serie[idx[m]] if m in idx else None for m in meses_ans]


def build_teste(caged, cnpj):
    meses_ans, ans = ans_empresarial_por_uf(27)
    out = {"gerado_em": datetime.now().strftime("%Y-%m-%d %H:%M"), "ans_de": meses_ans[0], "ans_ate": meses_ans[-1]}
    for nome, d in (("caged", caged), ("cnpj", cnpj)):
        if not d:
            out[nome] = {"antecipa": None, "motivo": "fonte não lida nesta rodada"}
            continue
        s = {u: alinhar(d["meses"], v["m"], meses_ans) for u, v in d["ufs"].items()}
        out[nome], det = testar_sinal(s, ans)
        print(f"Teste {nome}: {out[nome]}", flush=True)
        (HERE / f"teste-{nome}-por-uf.json").write_text(json.dumps(det, ensure_ascii=False, indent=1), encoding="utf-8")
    out["busca"] = {"antecipa": None, "motivo": "precisa de 24 meses da API do Google; roda no Maestro quando houver"}
    return out


# ---------------------------------------------------------------- demonstração (fictícia)
def build_demo(n_meses=27):
    import random
    random.seed(21)
    fim = month_shift(date.today().strftime("%Y%m"), -2)
    meses = [month_shift(fim, -i) for i in range(n_meses)][::-1]
    tot_c, tot_n = defaultdict(int), defaultdict(int)
    for uf in UFS:
        base = random.randint(200, 6000)
        for m in meses:
            for k in range(3):
                cm = f"{list(UF_COD.keys())[list(UF_COD.values()).index(uf)]}{k:04d}"
                tot_c[(m, uf, cm)] += int(random.gauss(base / 3, base / 4))
                tot_n[(m, uf, cm)] += max(0, int(random.gauss(base / 2, base / 8)))
    return caged_resumir(tot_c, meses), cnpj_resumir(tot_n, meses)


# ---------------------------------------------------------------- saída
def montar(caged, cnpj, teste=None, demo=False):
    p = {"formato": FORMATO, "gerado_em": datetime.now().strftime("%Y-%m-%d %H:%M"), "demo": demo}
    if caged:
        p["caged"] = caged
    if cnpj:
        p["cnpj"] = cnpj
    if teste:
        p["teste"] = teste
    return p


def gravar(p, destino=HERE / "sinais.json.gz"):
    txt = json.dumps(p, ensure_ascii=False, separators=(",", ":"))
    with gzip.open(destino, "wb", compresslevel=9) as gz:
        gz.write(txt.encode("utf-8"))
    print(f"{Path(destino).name}: {Path(destino).stat().st_size / 1e3:.0f} KB", flush=True)
    return destino


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--teste", action="store_true")
    ap.add_argument("--inspect", action="store_true")
    ap.add_argument("--meses", type=int, default=15)
    a = ap.parse_args(argv)
    if a.inspect:
        print("Caged:", caged_meses_disponiveis()[-6:])
        print("CNPJ:", cnpj_ultima_pasta())
        return 0
    if a.demo:
        caged, cnpj = build_demo()
        gravar(montar(caged, cnpj, demo=True))
        return 0
    n = max(a.meses, 27 if a.teste else 15)
    caged = cnpj = None
    erros = []
    try:
        caged = build_caged(n)
    except Exception as e:  # noqa: uma fonte fora do ar não derruba a outra
        erros.append(f"Caged: {e}")
        print(f"AVISO: Caged não lido ({e})", flush=True)
    try:
        ref = caged["competencia"] if caged else month_shift(date.today().strftime("%Y%m"), -1)
        cnpj = build_cnpj([month_shift(ref, -i) for i in range(n)][::-1])
    except Exception as e:  # noqa
        erros.append(f"CNPJ: {e}")
        print(f"AVISO: empresas abertas não lidas ({e})", flush=True)
    if not caged and not cnpj:
        print("ERRO: nenhuma fonte lida: " + "; ".join(erros), file=sys.stderr)
        return 1
    teste = build_teste(caged, cnpj) if a.teste else None
    gravar(montar(caged, cnpj, teste))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""
BRASILEIRÃO SÉRIE A E B SCANNER v15.0
✅ Escaneia Série A e B simultaneamente
✅ Mostra times, apostas, odds e edge no /scan
✅ Comandos: /scan, /hoje, /status, /apostas, /resultados, /custogol (para Série A)
"""

import sqlite3
import pandas as pd
import numpy as np
from scipy.stats import poisson
import requests
from datetime import datetime, timedelta
from tabulate import tabulate
import warnings
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
import logging

warnings.filterwarnings('ignore')

# ================================================================
# 🔐 CONFIGURAÇÕES GLOBAIS
# ================================================================

TELEGRAM_TOKEN = "8674658453:AAFzuVznLhJhcpoTy88eFFhvYPgDYs3fPbw"
ODDS_API_KEY = "36fbd21483a99612a9ebcf08c736184e"

VALOR_APOSTA_FIXA = 3.0
MIN_EDGE = 5.0
MAX_EDGE_REALISTA = 50
MAX_ODD_REALISTA = 10
N_JOGOS = 20
DECAIMENTO = 0.85
MAX_GOLS_ESPERADOS = 3.2
MIN_GOLS_ESPERADOS = 0.3
OVERDISPERSION_FACTOR = 1.2
DRAW_FACTOR = 0.95
MIN_JOGOS_CONFIANCA = 10

# ================================================================
# 📊 DEFINIÇÃO DAS COMPETIÇÕES (apenas Série A e B)
# ================================================================

COMPETICOES = {
    "brasileirao_a": {
        "nome": "Brasileirão Série A",
        "api_sport": "soccer_brazil_campeonato",
        "history_url": "https://www.football-data.co.uk/new/BRA.csv",
        "timezone_offset": -3,
        "db_suffix": "_bra_a",
        "csv_tem_chutes": True,
        "ativa": True
    },
    "brasileirao_b": {
        "nome": "Brasileirão Série B",
        "api_sport": "soccer_brazil_serie_b",
        "history_url": "https://www.football-data.co.uk/new/BRA2.csv",
        "timezone_offset": -3,
        "db_suffix": "_bra_b",
        "csv_tem_chutes": True,
        "ativa": True
    }
}

COMPETICOES_ATIVAS = [cid for cid, cfg in COMPETICOES.items() if cfg.get("ativa", True)]

# ================================================================
# 📊 BANCO DE DADOS (separado por competição)
# ================================================================

def get_db_suffix(comp_id):
    return COMPETICOES[comp_id]["db_suffix"]

def init_database(comp_id):
    suffix = get_db_suffix(comp_id)
    conn = sqlite3.connect(f'apostas{suffix}.db')
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS bets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            data_jogo TEXT, data_hora TEXT, jogo TEXT, mercado TEXT,
            odd REAL, edge REAL, probabilidade REAL, confianca REAL,
            valor_aposta REAL, bookmaker TEXT, status TEXT,
            resultado TEXT, lucro REAL, data_registro TEXT,
            data_atualizacao TEXT, gols_casa INTEGER, gols_fora INTEGER,
            tipo_mercado TEXT
        )
    ''')
    for col in ['confianca', 'tipo_mercado', 'data_hora']:
        try:
            c.execute(f"ALTER TABLE bets ADD COLUMN {col} TEXT")
        except: pass
    conn.commit()
    return conn

# ================================================================
# 🔤 MAPEAMENTO DE NOMES (BRASILEIRÃO)
# ================================================================

TRADUCAO_BR = {
    "Atletico Mineiro": "Atletico-MG", "Atlético Mineiro": "Atletico-MG",
    "Atletico Paranaense": "Athletico-PR", "Athletico Paranaense": "Athletico-PR",
    "Bragantino-SP": "Bragantino", "Red Bull Bragantino": "Bragantino",
    "Vasco da Gama": "Vasco", "Botafogo": "Botafogo RJ", "Flamengo": "Flamengo RJ",
    "Grêmio": "Gremio", "Fluminense FC": "Fluminense", "EC Bahia": "Bahia",
    "Ceara SC": "Ceara", "Fortaleza EC": "Fortaleza", "Goias EC": "Goias",
    "Cuiaba EC": "Cuiaba", "Corinthians": "Corinthians", "Palmeiras": "Palmeiras",
    "Santos": "Santos", "Sao Paulo": "Sao Paulo", "Internacional": "Internacional",
    "Vitoria": "Vitoria", "Cruzeiro": "Cruzeiro", "Coritiba": "Coritiba",
    "Juventude": "Juventude", "Avai": "Avai", "America MG": "America MG",
    "Remo": "Remo", "Mirassol": "Mirassol", "Chapecoense": "Chapecoense-SC"
}

def traduzir_nome(nome_api, comp_id):
    return TRADUCAO_BR.get(nome_api, nome_api)

# ================================================================
# 📈 CARREGAMENTO DE DADOS HISTÓRICOS
# ================================================================

_cache_historico = {}

def carregar_historico(comp_id):
    global _cache_historico
    if comp_id in _cache_historico:
        return _cache_historico[comp_id]
    cfg = COMPETICOES[comp_id]
    url = cfg["history_url"]
    try:
        print(f"   📥 Baixando dados históricos da {cfg['nome']}...")
        raw = pd.read_csv(url, on_bad_lines='skip')
        colunas_necessarias = ['Date', 'Home', 'Away', 'HG', 'AG']
        colunas_chutes = ['HS', 'AS'] if cfg["csv_tem_chutes"] else []
        colunas_usar = colunas_necessarias + [c for c in colunas_chutes if c in raw.columns]
        df = raw[colunas_usar].dropna().copy()
        df['Date'] = pd.to_datetime(df['Date'], dayfirst=True, errors='coerce')
        df = df.dropna(subset=['Date']).sort_values('Date').reset_index(drop=True)
        if len(df) == 0:
            return None, 0, 0, 0, None, None
        m_casa = df['HG'].mean()
        m_fora = df['AG'].mean()
        f_casa = m_casa / ((m_casa + m_fora) / 2) if (m_casa + m_fora) > 0 else 1.0
        if cfg["csv_tem_chutes"] and 'HS' in df.columns and 'AS' in df.columns:
            media_chutes_casa = df['HS'].mean()
            media_chutes_fora = df['AS'].mean()
        else:
            media_chutes_casa = media_chutes_fora = None
        print(f"   ✅ {len(df)} jogos carregados")
        print(f"   📊 Média de gols: Casa {m_casa:.2f} | Fora {m_fora:.2f}")
        if media_chutes_casa:
            print(f"   📊 Média de chutes: Casa {media_chutes_casa:.1f} | Fora {media_chutes_fora:.1f}")
        _cache_historico[comp_id] = (df, m_casa, m_fora, f_casa, media_chutes_casa, media_chutes_fora)
        return _cache_historico[comp_id]
    except Exception as e:
        print(f"   ❌ Erro ao carregar {cfg['nome']}: {e}")
        return None, 0, 0, 0, None, None

# ================================================================
# 🎲 BUSCA DE ODDS
# ================================================================

def buscar_odds(comp_id):
    cfg = COMPETICOES[comp_id]
    try:
        print(f"   🔍 Buscando odds para {cfg['nome']}...")
        url = f'https://api.the-odds-api.com/v4/sports/{cfg["api_sport"]}/odds'
        params = {'apiKey': ODDS_API_KEY, 'regions': 'us,uk,eu', 'markets': 'h2h,totals', 'oddsFormat': 'decimal'}
        response = requests.get(url, params=params, timeout=15)
        if response.status_code == 200:
            jogos = response.json()
            print(f"   ✅ {len(jogos)} jogos encontrados")
            return jogos
        else:
            print(f'   ❌ HTTP {response.status_code} para {cfg["api_sport"]}')
            return []
    except Exception as e:
        print(f'   ❌ Erro: {e}')
        return []

def extrair_melhores_odds(jogo):
    odds = {'1': None, 'X': None, '2': None, 'over25': None, 'under25': None, 'over15': None, 'under15': None}
    bookmaker = {k: None for k in odds}
    for book in jogo.get('bookmakers', []):
        bk_name = book.get('key')
        for market in book.get('markets', []):
            if market['key'] == 'h2h':
                for outcome in market['outcomes']:
                    nome = outcome['name'].lower()
                    price = outcome['price']
                    if jogo.get('home_team', '').lower() in nome:
                        if odds['1'] is None or price > odds['1']:
                            odds['1'] = price; bookmaker['1'] = bk_name
                    elif jogo.get('away_team', '').lower() in nome:
                        if odds['2'] is None or price > odds['2']:
                            odds['2'] = price; bookmaker['2'] = bk_name
                    else:
                        if odds['X'] is None or price > odds['X']:
                            odds['X'] = price; bookmaker['X'] = bk_name
            elif market['key'] == 'totals':
                for outcome in market['outcomes']:
                    try:
                        point = float(outcome.get('point', 0))
                    except:
                        continue
                    price = outcome['price']
                    if abs(point - 2.5) < 0.01:
                        if outcome['name'] == 'Over':
                            if odds['over25'] is None or price > odds['over25']:
                                odds['over25'] = price; bookmaker['over25'] = bk_name
                        elif outcome['name'] == 'Under':
                            if odds['under25'] is None or price > odds['under25']:
                                odds['under25'] = price; bookmaker['under25'] = bk_name
                    elif abs(point - 1.5) < 0.01:
                        if outcome['name'] == 'Over':
                            if odds['over15'] is None or price > odds['over15']:
                                odds['over15'] = price; bookmaker['over15'] = bk_name
                        elif outcome['name'] == 'Under':
                            if odds['under15'] is None or price > odds['under15']:
                                odds['under15'] = price; bookmaker['under15'] = bk_name
    return odds, bookmaker

# ================================================================
# 📊 MODELO POISSON
# ================================================================

def media_ponderada(serie):
    n = len(serie)
    if n == 0: return 0.0
    pesos = np.array([DECAIMENTO ** (n - 1 - i) for i in range(n)])
    return float(np.dot(serie.values, pesos / pesos.sum()))

def buscar_jogos_time(df, nome, coluna):
    if not nome or df is None or df.empty: return pd.DataFrame()
    exato = df[df[coluna] == nome]
    if len(exato) >= 3: return exato
    parcial = df[df[coluna].str.contains(nome, case=False, na=False, regex=False)]
    return parcial

def calcular_expectativas(df, tc, tf, m_casa, m_fora, f_casa):
    if df is None or df.empty: return None, None, {}
    jc = buscar_jogos_time(df, tc, 'Home').tail(N_JOGOS)
    jf = buscar_jogos_time(df, tf, 'Away').tail(N_JOGOS)
    if len(jc) < 3 or len(jf) < 3: return None, None, {}
    atk_c = media_ponderada(jc['HG']); def_c = media_ponderada(jc['AG'])
    atk_f = media_ponderada(jf['AG']); def_f = media_ponderada(jf['HG'])
    peso_liga = 0.3
    atk_c_aj = atk_c*(1-peso_liga) + m_casa*peso_liga
    def_f_aj = def_f*(1-peso_liga) + m_fora*peso_liga
    atk_f_aj = atk_f*(1-peso_liga) + m_fora*peso_liga
    def_c_aj = def_c*(1-peso_liga) + m_casa*peso_liga
    exp_c = (atk_c_aj/max(m_casa,0.1)) * (def_f_aj/max(m_fora,0.1)) * m_casa * f_casa
    exp_f = (atk_f_aj/max(m_fora,0.1)) * (def_c_aj/max(m_casa,0.1)) * m_fora * (1/f_casa)
    exp_c = min(max(exp_c, MIN_GOLS_ESPERADOS), MAX_GOLS_ESPERADOS)
    exp_f = min(max(exp_f, MIN_GOLS_ESPERADOS), MAX_GOLS_ESPERADOS)
    confianca = min(1.0, (len(jc)+len(jf)) / (2*MIN_JOGOS_CONFIANCA))
    return exp_c, exp_f, {'confianca': confianca}

def calcular_mercados_avancados(exp_c, exp_f, mg_max=15):
    exp_c_adj = exp_c * OVERDISPERSION_FACTOR
    exp_f_adj = exp_f * OVERDISPERSION_FACTOR
    mg = min(int(max(exp_c_adj, exp_f_adj)*2.5)+2, mg_max)
    mg = max(mg, 9)
    m = np.zeros((mg, mg))
    for i in range(mg):
        for j in range(mg):
            m[i][j] = poisson.pmf(i, exp_c_adj) * poisson.pmf(j, exp_f_adj)
    p1_raw = float(np.sum(np.tril(m, -1)))
    px_raw = float(np.sum(np.diag(m)))
    p2_raw = float(np.sum(np.triu(m, 1)))
    total = p1_raw + px_raw + p2_raw
    p1 = p1_raw / total
    px = px_raw / total * DRAW_FACTOR
    p2 = p2_raw / total
    soma = p1+px+p2
    p1 /= soma; px /= soma; p2 /= soma
    pu25 = float(sum(m[i][j] for i in range(mg) for j in range(mg) if i+j <= 2))
    pu15 = float(sum(m[i][j] for i in range(mg) for j in range(mg) if i+j <= 1))
    prob_btts = 0.0
    for i in range(1, mg):
        for j in range(1, mg):
            prob_btts += m[i][j]
    return {
        '1': p1, 'X': px, '2': p2,
        'over25': 1 - pu25, 'under25': pu25,
        'over15': 1 - pu15, 'under15': pu15,
        'btts': prob_btts, 'no_btts': 1 - prob_btts
    }

def registrar_aposta(conn, oportunidade, tipo_mercado, confianca, data_hora_str):
    try:
        c = conn.cursor()
        c.execute('''
            INSERT INTO bets (data_jogo, data_hora, jogo, mercado, odd, edge, probabilidade, confianca,
            valor_aposta, bookmaker, status, data_registro, tipo_mercado)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (oportunidade['data'], data_hora_str, oportunidade['jogo'], oportunidade['mercado'],
              oportunidade['odd'], oportunidade['edge'], oportunidade['probabilidade'], confianca,
              VALOR_APOSTA_FIXA, oportunidade.get('bookmaker', ''), 'pendente', datetime.now().isoformat(), tipo_mercado))
        conn.commit()
        return True
    except Exception as e:
        print(f'   ❌ Erro ao registrar: {e}')
        return False

# ================================================================
# 🔍 SCANNER PARA UMA COMPETIÇÃO
# ================================================================

def scanner_competicao(comp_id, filtrar_hoje=False):
    cfg = COMPETICOES[comp_id]
    print(f"\n--- Escaneando {cfg['nome']} ---")
    df, m_casa, m_fora, f_casa, _, _ = carregar_historico(comp_id)
    if df is None:
        print(f"   ❌ Histórico não disponível para {cfg['nome']}")
        return []
    jogos = buscar_odds(comp_id)
    if not jogos:
        print(f"   ⚠️ Nenhum jogo encontrado para {cfg['nome']}")
        return []
    print(f"   Analisando {len(jogos)} jogos...")
    oportunidades = []
    conn = init_database(comp_id)
    data_hoje = datetime.now().date()
    for jogo in jogos:
        casa_api = jogo.get('home_team', '')
        fora_api = jogo.get('away_team', '')
        casa = traduzir_nome(casa_api, comp_id)
        fora = traduzir_nome(fora_api, comp_id)
        if not casa or not fora: continue
        commence_time = jogo.get('commence_time', '')
        data_hora_obj = datetime.fromisoformat(commence_time.replace('Z', '+00:00')) if commence_time else None
        data_jogo_obj = data_hora_obj.date() if data_hora_obj else None
        if filtrar_hoje and data_jogo_obj and data_jogo_obj != data_hoje:
            continue
        exp_c, exp_f, meta = calcular_expectativas(df, casa, fora, m_casa, m_fora, f_casa)
        if exp_c is None: continue
        confianca = meta['confianca']
        probs = calcular_mercados_avancados(exp_c, exp_f)
        odds, books = extrair_melhores_odds(jogo)
        data_hora_str = data_hora_obj.strftime('%d/%m %H:%M') if data_hora_obj else ''
        data_jogo_str = data_hora_obj.strftime('%Y-%m-%d') if data_hora_obj else ''
        mercados = [
            ('1', f'1 - {casa_api[:20]}', probs['1'], 'vitoria_casa'),
            ('X', 'X - Empate', probs['X'], 'empate'),
            ('2', f'2 - {fora_api[:20]}', probs['2'], 'vitoria_fora'),
            ('over15', 'Over 1.5', probs['over15'], 'over_under'),
            ('over25', 'Over 2.5', probs['over25'], 'over_under'),
            ('btts', 'BTTS', probs['btts'], 'btts'),
        ]
        for m_key, label, prob, tipo in mercados:
            odd = odds.get(m_key)
            if odd and prob > 0 and odd <= MAX_ODD_REALISTA:
                edge = (odd / (1.0/prob) - 1) * 100
                edge_min_dinamico = MIN_EDGE + (1 - confianca) * 5
                if edge >= edge_min_dinamico and edge <= MAX_EDGE_REALISTA:
                    oportunidade = {
                        'data': data_jogo_str,
                        'jogo': f'{casa_api} × {fora_api}',
                        'mercado': label,
                        'odd': odd,
                        'edge': edge,
                        'probabilidade': prob,
                        'bookmaker': books.get(m_key, 'API'),
                    }
                    oportunidades.append(oportunidade)
                    registrar_aposta(conn, oportunidade, tipo, confianca, data_hora_str)
    conn.close()
    print(f"   ✅ {len(oportunidades)} oportunidades encontradas")
    return oportunidades

# ================================================================
# 🤖 COMANDOS DO TELEGRAM
# ================================================================

logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)
logger = logging.getLogger(__name__)

comp_atual = "brasileirao_a"  # padrão

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"🤖 *BRASILEIRÃO SCANNER v15.0*\n"
        f"💰 Apostas fictícias: R$ {VALOR_APOSTA_FIXA:.2f}\n"
        f"🏆 Competições ativas: Série A e Série B\n\n"
        f"*Comandos:*\n"
        f"/scan – Escaneia Série A e B e mostra as apostas\n"
        f"/hoje – Idem, apenas jogos de hoje\n"
        f"/setcomp [brasileirao_a|brasileirao_b] – Troca competição atual\n"
        f"/custogol – Eficiência (chutes/gol) da competição atual\n"
        f"/status – Performance da competição atual\n"
        f"/apostas – Últimas apostas da competição atual\n"
        f"/resultados – Atualiza resultados\n"
        f"/proximos – Lista próximos jogos\n"
        f"/ajuda – Ajuda", parse_mode='Markdown'
    )

async def scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🔍 *Escaneando Série A e Série B...*", parse_mode='Markdown')
    msg = await update.message.reply_text("📊 Processando...")
    total_op = 0
    relatorio = ""
    for comp_id in COMPETICOES_ATIVAS:
        ops = scanner_competicao(comp_id, filtrar_hoje=False)
        total_op += len(ops)
        relatorio += f"\n\n🏆 *{COMPETICOES[comp_id]['nome']}*: {len(ops)} apostas"
        if ops:
            conn = init_database(comp_id)
            c = conn.cursor()
            try:
                c.execute("SELECT data_hora, jogo, mercado, odd, edge FROM bets ORDER BY id DESC LIMIT 5")
                recentes = c.fetchall()
            except:
                recentes = []
            conn.close()
            if recentes:
                relatorio += f"\n   *Exemplos das últimas apostas:*"
                for dh, jogo, merc, odd, edge in recentes[:5]:
                    relatorio += f"\n   🕒 {dh} – *{jogo}* → {merc} @ {odd:.2f} (Edge +{edge:.1f}%)"
    await msg.edit_text(f"✅ *Escaneamento concluído!*{relatorio}\n\n📊 *Total de apostas registradas:* {total_op}", parse_mode='Markdown')

async def hoje(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("📅 *Buscando jogos de HOJE na Série A e B...*", parse_mode='Markdown')
    msg = await update.message.reply_text("📊 Processando...")
    total_op = 0
    relatorio = ""
    for comp_id in COMPETICOES_ATIVAS:
        ops = scanner_competicao(comp_id, filtrar_hoje=True)
        total_op += len(ops)
        relatorio += f"\n\n🏆 *{COMPETICOES[comp_id]['nome']}*: {len(ops)} apostas"
        if ops:
            conn = init_database(comp_id)
            c = conn.cursor()
            try:
                c.execute("SELECT data_hora, jogo, mercado, odd, edge FROM bets ORDER BY id DESC LIMIT 5")
                recentes = c.fetchall()
            except:
                recentes = []
            conn.close()
            if recentes:
                relatorio += f"\n   *Exemplos das últimas apostas:*"
                for dh, jogo, merc, odd, edge in recentes[:5]:
                    relatorio += f"\n   🕒 {dh} – *{jogo}* → {merc} @ {odd:.2f} (Edge +{edge:.1f}%)"
    await msg.edit_text(f"✅ *Apostas de hoje registradas!*{relatorio}\n\n📊 *Total:* {total_op}", parse_mode='Markdown')

async def setcomp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global comp_atual
    if not context.args or context.args[0] not in COMPETICOES:
        await update.message.reply_text(f"❌ Competição inválida. Opções: {', '.join(COMPETICOES.keys())}")
        return
    comp_atual = context.args[0]
    await update.message.reply_text(f"✅ Competição atual alterada para *{COMPETICOES[comp_atual]['nome']}*", parse_mode='Markdown')

async def custogol(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cfg = COMPETICOES[comp_atual]
    if not cfg["csv_tem_chutes"]:
        await update.message.reply_text("❌ Dados de chutes não disponíveis para esta competição.")
        return
    df, _, _, _, _, _ = carregar_historico(comp_atual)
    if df is None or 'HS' not in df.columns:
        await update.message.reply_text("❌ Histórico sem dados de chutes.")
        return
    times = set(df['Home'].unique()) | set(df['Away'].unique())
    stats = []
    for time in times:
        chutes = df[df['Home']==time]['HS'].sum() + df[df['Away']==time]['AS'].sum()
        gols = df[df['Home']==time]['HG'].sum() + df[df['Away']==time]['AG'].sum()
        if gols > 0:
            custo = chutes / gols
            stats.append((time, chutes, gols, custo))
    if not stats:
        await update.message.reply_text("Sem dados suficientes.")
        return
    stats.sort(key=lambda x: x[3])
    texto = f"📊 *CUSTO DO GOL - {cfg['nome'].upper()}*\n\n🔹 *Mais eficientes (menos chutes/gol):*\n"
    for i, (t, ch, gl, c) in enumerate(stats[:5], 1):
        texto += f"{i}. *{t}* – {c:.1f} chutes/gol ({ch} ch, {gl} gl)\n"
    texto += "\n🔸 *Menos eficientes:*\n"
    for i, (t, ch, gl, c) in enumerate(stats[-5:][::-1], 1):
        texto += f"{i}. *{t}* – {c:.1f} chutes/gol ({ch} ch, {gl} gl)\n"
    await update.message.reply_text(texto, parse_mode='Markdown')

async def proximos(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"📅 *Próximos jogos da {COMPETICOES[comp_atual]['nome']}...*", parse_mode='Markdown')
    jogos = buscar_odds(comp_atual)
    if not jogos:
        await update.message.reply_text("❌ Nenhum jogo encontrado.")
        return
    texto = f"📋 *PRÓXIMOS JOGOS - {COMPETICOES[comp_atual]['nome']}*\n\n"
    for jogo in jogos[:20]:
        casa = jogo.get('home_team', '?')
        fora = jogo.get('away_team', '?')
        commence = jogo.get('commence_time', '')
        if commence:
            try:
                dt = datetime.fromisoformat(commence.replace('Z', '+00:00'))
                offset = COMPETICOES[comp_atual]["timezone_offset"]
                dt_local = dt + timedelta(hours=offset)
                hora_str = dt_local.strftime('%d/%m %H:%M')
            except:
                hora_str = commence[:16]
        else:
            hora_str = 'data não informada'
        odd_exemplo = None
        for book in jogo.get('bookmakers', []):
            if book.get('key') == 'bet365':
                for market in book.get('markets', []):
                    if market.get('key') == 'h2h':
                        for out in market.get('outcomes', []):
                            if out.get('name') == casa:
                                odd_exemplo = out.get('price')
                                break
                if odd_exemplo: break
        odd_text = f" (odd {odd_exemplo:.2f})" if odd_exemplo else ""
        texto += f"• *{casa} × {fora}* - {hora_str}{odd_text}\n"
    await update.message.reply_text(texto, parse_mode='Markdown')

async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    conn = init_database(comp_atual)
    c = conn.cursor()
    c.execute("SELECT COUNT(*) FROM bets WHERE status='finalizada'"); total = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM bets WHERE resultado='vencida'"); vencidas = c.fetchone()[0]
    c.execute("SELECT SUM(lucro) FROM bets WHERE lucro IS NOT NULL"); lucro = c.fetchone()[0] or 0.0
    c.execute("SELECT COUNT(*) FROM bets WHERE status='pendente'"); pendentes = c.fetchone()[0]
    roi = (lucro / (total * VALOR_APOSTA_FIXA)) * 100 if total > 0 else 0
    taxa = (vencidas/total*100) if total>0 else 0
    texto = f"📊 *Performance - {COMPETICOES[comp_atual]['nome']}*\nTotal: {total}\nVencidas: {vencidas}\nPerdidas: {total-vencidas}\nTaxa: {taxa:.1f}%\nLucro: R$ {lucro:.2f}\nROI: {roi:.1f}%\nPendentes: {pendentes}"
    conn.close()
    await update.message.reply_text(texto, parse_mode='Markdown')

async def apostas(update: Update, context: ContextTypes.DEFAULT_TYPE):
    conn = init_database(comp_atual)
    try:
        df = pd.read_sql_query('SELECT data_hora, jogo, mercado, odd, resultado, lucro, status, confianca FROM bets ORDER BY id DESC LIMIT 15', conn)
    except:
        df = pd.read_sql_query('SELECT "?" as data_hora, jogo, mercado, odd, resultado, lucro, status, confianca FROM bets ORDER BY id DESC LIMIT 15', conn)
    conn.close()
    if df.empty:
        await update.message.reply_text("Nenhuma aposta registrada.")
        return
    linhas = []
    for _, row in df.iterrows():
        dh = row['data_hora'] if row['data_hora'] and row['data_hora'] != '?' else '?'
        if row['status'] == 'finalizada':
            res = "✅" if row['resultado']=='vencida' else "❌"
            lucro_str = f"+{row['lucro']:.2f}" if row['lucro']>=0 else f"{row['lucro']:.2f}"
        else:
            res = "⏳"; lucro_str = "?"
        conf = f"{row['confianca']*100:.0f}%" if pd.notna(row['confianca']) else "?%"
        linhas.append([dh, row['jogo'][:25], row['mercado'][:12], f"{row['odd']:.2f}", res, lucro_str, conf])
    tab = tabulate(linhas, headers=['Horário','Jogo','Mercado','Odd','Res','Lucro','Conf'])
    await update.message.reply_text(f"📋 *Últimas apostas - {COMPETICOES[comp_atual]['nome']}*\n```\n{tab}\n```", parse_mode='Markdown')

def verificar_resultado_mercado(mercado, gc, ga):
    total = gc+ga
    if 'Over 1.5' in mercado: return total >= 2
    if 'Under 1.5' in mercado: return total <= 1
    if 'Over 2.5' in mercado: return total >= 3
    if 'Under 2.5' in mercado: return total <= 2
    if 'BTTS' in mercado: return gc>0 and ga>0
    if '1 -' in mercado: return gc > ga
    if '2 -' in mercado: return ga > gc
    if 'Empate' in mercado: return gc == ga
    return False

async def resultados(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"🔄 Atualizando resultados da {COMPETICOES[comp_atual]['nome']}...")
    conn = init_database(comp_atual)
    try:
        url = COMPETICOES[comp_atual]["history_url"]
        df_res = pd.read_csv(url, on_bad_lines='skip')
        df_res = df_res[['Date', 'Home', 'Away', 'HG', 'AG']].dropna().tail(100)
        df_res['Date'] = pd.to_datetime(df_res['Date'], dayfirst=True, errors='coerce')
        resultados_dict = {}
        for _, row in df_res.iterrows():
            key = f"{row['Home']} × {row['Away']}"
            resultados_dict[key] = (int(row['HG']), int(row['AG']))
        c = conn.cursor()
        c.execute("SELECT id, jogo, mercado, odd FROM bets WHERE status='pendente'")
        pendentes = c.fetchall()
        atualizadas = 0
        for aid, jogo, mercado, odd in pendentes:
            for key, (gc, ga) in resultados_dict.items():
                if jogo.lower() in key.lower() or key.lower() in jogo.lower():
                    venceu = verificar_resultado_mercado(mercado, gc, ga)
                    lucro = VALOR_APOSTA_FIXA * (odd - 1) if venceu else -VALOR_APOSTA_FIXA
                    res = 'vencida' if venceu else 'perdida'
                    c.execute("UPDATE bets SET status='finalizada', resultado=?, lucro=?, gols_casa=?, gols_fora=?, data_atualizacao=? WHERE id=?",
                              (res, lucro, gc, ga, datetime.now().isoformat(), aid))
                    atualizadas += 1
                    break
        conn.commit()
        await update.message.reply_text(f"✅ {atualizadas} apostas atualizadas.")
    except Exception as e:
        await update.message.reply_text(f"❌ Erro: {e}")
    finally:
        conn.close()

async def ajuda(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 *Ajuda v15.0*\n\n"
        "*Comandos:*\n"
        "/scan – Escaneia Série A e B e mostra as apostas (times, mercados, odds, edge)\n"
        "/hoje – Idem, apenas jogos de hoje\n"
        "/setcomp [brasileirao_a|brasileirao_b] – Troca a competição atual\n"
        "/custogol – Mostra eficiência (chutes/gol) da competição atual\n"
        "/proximos – Lista próximos jogos da competição atual\n"
        "/status – Performance da competição atual\n"
        "/apostas – Últimas apostas da competição atual\n"
        "/resultados – Atualiza resultados da competição atual\n"
        "/ajuda – Este menu\n\n"
        "ℹ️ O /scan e /hoje escaneiam *ambas as Séries* e exemplicam as últimas apostas registradas.\n"
        "Os comandos de performance (status, apostas, resultados) operam sobre a competição atual (use /setcomp para mudar).",
        parse_mode='Markdown'
    )

def main():
    print("\n" + "="*60)
    print("  🚀 INICIANDO BOT BRASILEIRÃO SÉRIE A e B v15.0")
    print("  🏆 Escaneia ambas as divisões")
    print("="*60)
    if not TELEGRAM_TOKEN:
        print("❌ Token não configurado!")
        return
    for comp_id in COMPETICOES_ATIVAS:
        init_database(comp_id)
    application = Application.builder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("scan", scan))
    application.add_handler(CommandHandler("hoje", hoje))
    application.add_handler(CommandHandler("setcomp", setcomp))
    application.add_handler(CommandHandler("custogol", custogol))
    application.add_handler(CommandHandler("proximos", proximos))
    application.add_handler(CommandHandler("status", status))
    application.add_handler(CommandHandler("apostas", apostas))
    application.add_handler(CommandHandler("resultados", resultados))
    application.add_handler(CommandHandler("ajuda", ajuda))
    print("✅ Bot configurado. Rodando...")
    application.run_polling()

if __name__ == '__main__':
    main()
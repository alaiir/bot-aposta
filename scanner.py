# scanner.py
import sqlite3
import pandas as pd
import numpy as np
from scipy.stats import poisson
import requests
from datetime import datetime, timedelta
import time

# Parâmetros globais
VALOR_APOSTA_FIXA = 3.0
DEFAULT_MIN_EDGE = 5.0
MAX_EDGE_REALISTA = 50
MAX_ODD_REALISTA = 10
N_JOGOS = 20
DECAIMENTO = 0.85
OVERDISPERSION_FACTOR = 1.2
DRAW_FACTOR = 0.95
MIN_JOGOS_CONFIANCA = 10

def init_database(db_suffix=""):
    conn = sqlite3.connect(f'brasileirao_bot{db_suffix}.db')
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

def carregar_historico(url):
    """Carrega histórico de uma URL específica (football-data.co.uk)"""
    try:
        # Tentativa com header para evitar bloqueio
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        raw = pd.read_csv(url, on_bad_lines='skip', header=0, encoding='latin1', engine='python')
        # Verifica se as colunas existem
        if 'Date' not in raw.columns or 'Home' not in raw.columns or 'Away' not in raw.columns or 'HG' not in raw.columns or 'AG' not in raw.columns:
            # Tenta encontrar colunas alternativas (alguns CSVs usam nomes diferentes)
            possible_cols = {'Date': ['Date', 'data'], 'Home': ['Home', 'Casa'], 'Away': ['Away', 'Fora'], 'HG': ['HG', 'GolsCasa'], 'AG': ['AG', 'GolsFora']}
            for standard, variants in possible_cols.items():
                for v in variants:
                    if v in raw.columns:
                        raw.rename(columns={v: standard}, inplace=True)
                        break
        df = raw[['Date', 'Home', 'Away', 'HG', 'AG']].dropna().copy()
        df['Date'] = pd.to_datetime(df['Date'], dayfirst=True, errors='coerce')
        df = df.dropna(subset=['Date']).sort_values('Date').reset_index(drop=True)
        if len(df) == 0:
            return None, 0, 0, 0
        m_casa = df['HG'].mean()
        m_fora = df['AG'].mean()
        f_casa = m_casa / ((m_casa + m_fora) / 2) if (m_casa + m_fora) > 0 else 1.0
        return df, m_casa, m_fora, f_casa
    except Exception as e:
        print(f"   ❌ Erro ao carregar histórico de {url}: {e}")
        return None, 0, 0, 0

def buscar_odds(api_sport, api_key):
    """Busca odds da The Odds API para um esporte específico"""
    try:
        url = f'https://api.the-odds-api.com/v4/sports/{api_sport}/odds'
        params = {'apiKey': api_key, 'regions': 'us,uk,eu', 'markets': 'h2h,totals', 'oddsFormat': 'decimal'}
        response = requests.get(url, params=params, timeout=15)
        if response.status_code == 200:
            return response.json()
        else:
            print(f"   ⚠️ HTTP {response.status_code} para {api_sport}")
            return []
    except Exception as e:
        print(f"   ❌ Erro ao buscar odds: {e}")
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
    exp_c = min(max(exp_c, 0.3), 3.2)
    exp_f = min(max(exp_f, 0.3), 3.2)
    confianca = min(1.0, (len(jc)+len(jf)) / (2*MIN_JOGOS_CONFIANCA))
    return exp_c, exp_f, {'confianca': confianca}

def calcular_mercados_avancados(exp_c, exp_f):
    exp_c_adj = exp_c * OVERDISPERSION_FACTOR
    exp_f_adj = exp_f * OVERDISPERSION_FACTOR
    mg = min(int(max(exp_c_adj, exp_f_adj)*2.5)+2, 15)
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

def registrar_aposta(conn, oportunidade, tipo_mercado, confianca, data_hora_str, valor_aposta):
    try:
        c = conn.cursor()
        c.execute('''
            INSERT INTO bets (data_jogo, data_hora, jogo, mercado, odd, edge, probabilidade, confianca,
            valor_aposta, bookmaker, status, data_registro, tipo_mercado)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (oportunidade['data'], data_hora_str, oportunidade['jogo'], oportunidade['mercado'],
              oportunidade['odd'], oportunidade['edge'], oportunidade['probabilidade'], confianca,
              valor_aposta, oportunidade.get('bookmaker', ''), 'pendente', datetime.now().isoformat(), tipo_mercado))
        conn.commit()
        return True
    except Exception as e:
        print(f"   ❌ Erro ao registrar: {e}")
        return False

def scanner_liga(league_config, api_key, valor_aposta=3.0, min_edge=5.0, filtrar_hoje=False):
    """Executa o scanner para uma liga específica"""
    print(f"\n--- Escaneando {league_config['name']} ---")
    df, m_casa, m_fora, f_casa = carregar_historico(league_config['history_url'])
    if df is None:
        print(f"   ❌ Histórico não disponível para {league_config['name']}")
        return []
    jogos = buscar_odds(league_config['api_sport'], api_key)
    if not jogos:
        print(f"   ⚠️ Nenhum jogo encontrado para {league_config['name']}")
        return []
    oportunidades = []
    conn = init_database(league_config.get('db_suffix', ''))
    hoje = datetime.now().date()
    for jogo in jogos:
        casa_api = jogo.get('home_team', '')
        fora_api = jogo.get('away_team', '')
        if not casa_api or not fora_api:
            continue
        commence = jogo.get('commence_time', '')
        dt_obj = datetime.fromisoformat(commence.replace('Z', '+00:00')) if commence else None
        if filtrar_hoje and dt_obj and dt_obj.date() != hoje:
            continue
        exp_c, exp_f, meta = calcular_expectativas(df, casa_api, fora_api, m_casa, m_fora, f_casa)
        if exp_c is None:
            continue
        probs = calcular_mercados_avancados(exp_c, exp_f)
        odds, books = extrair_melhores_odds(jogo)
        data_hora_str = dt_obj.strftime('%d/%m %H:%M') if dt_obj else ''
        mercados = [
            ('1', f'1 - {casa_api[:20]}', probs['1'], 'vitoria_casa'),
            ('X', 'X - Empate', probs['X'], 'empate'),
            ('2', f'2 - {fora_api[:20]}', probs['2'], 'vitoria_fora'),
            ('over25', 'Over 2.5', probs['over25'], 'over_under'),
            ('btts', 'BTTS', probs['btts'], 'btts'),
        ]
        for m_key, label, prob, tipo in mercados:
            odd = odds.get(m_key)
            if odd and prob > 0 and odd <= MAX_ODD_REALISTA:
                edge = (odd / (1.0/prob) - 1) * 100
                if edge >= min_edge and edge <= MAX_EDGE_REALISTA:
                    oportunidade = {
                        'data': dt_obj.strftime('%Y-%m-%d') if dt_obj else '',
                        'jogo': f'{casa_api} × {fora_api}',
                        'mercado': label,
                        'odd': odd,
                        'edge': edge,
                        'probabilidade': prob,
                        'bookmaker': books.get(m_key, 'API')
                    }
                    oportunidades.append(oportunidade)
                    registrar_aposta(conn, oportunidade, tipo, meta['confianca'], data_hora_str, valor_aposta)
    conn.close()
    print(f"   ✅ {len(oportunidades)} oportunidades encontradas")
    return oportunidades
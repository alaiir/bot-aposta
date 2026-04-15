# leagues.py
# Configurações das ligas suportadas (apenas com URLs de histórico válidas)

LEAGUES = {
    "brasileirao_a": {
        "name": "Brasileirão Série A",
        "api_sport": "soccer_brazil_campeonato",
        "history_url": "https://www.football-data.co.uk/new/BRA.csv",
        "timezone_offset": -3,
        "db_suffix": "_bra",
        "active": True
    },
    "brasileirao_b": {
        "name": "Brasileirão Série B",
        "api_sport": "soccer_brazil_campeonato",  # mesma API, mas os dados retornam apenas Série A? Infelizmente a The Odds API não tem Série B. Vamos deixar inativa.
        "history_url": "https://www.football-data.co.uk/new/BRA2.csv",
        "timezone_offset": -3,
        "db_suffix": "_bra_b",
        "active": False  # Desativada porque a API de odds não cobre Série B
    },
    "premier_league": {
        "name": "Premier League",
        "api_sport": "soccer_epl",
        "history_url": "https://www.football-data.co.uk/new/ENG-PremierLeague.csv",
        "timezone_offset": 0,
        "db_suffix": "_epl",
        "active": True
    },
    "la_liga": {
        "name": "La Liga",
        "api_sport": "soccer_spain_la_liga",
        "history_url": "https://www.football-data.co.uk/new/ESP-LaLiga.csv",
        "timezone_offset": 1,
        "db_suffix": "_laliga",
        "active": True
    },
    "serie_a_ita": {
        "name": "Série A Italiana",
        "api_sport": "soccer_italy_serie_a",
        "history_url": "https://www.football-data.co.uk/new/ITA-SerieA.csv",
        "timezone_offset": 1,
        "db_suffix": "_ita",
        "active": True
    },
    "bundesliga": {
        "name": "Bundesliga",
        "api_sport": "soccer_germany_bundesliga",
        "history_url": "https://www.football-data.co.uk/new/GER-Bundesliga.csv",
        "timezone_offset": 1,
        "db_suffix": "_bund",
        "active": True
    },
    "ligue_1": {
        "name": "Ligue 1",
        "api_sport": "soccer_france_ligue_one",
        "history_url": "https://www.football-data.co.uk/new/FRA-Ligue1.csv",
        "timezone_offset": 1,
        "db_suffix": "_ligue1",
        "active": True
    },
    "eredivisie": {
        "name": "Eredivisie",
        "api_sport": "soccer_netherlands_eredivisie",
        "history_url": "https://www.football-data.co.uk/new/NED-Eredivisie.csv",
        "timezone_offset": 1,
        "db_suffix": "_ered",
        "active": False  # A The Odds API pode não ter, testar depois
    }
}

def get_active_leagues():
    """Retorna apenas as ligas com active=True"""
    return {k: v for k, v in LEAGUES.items() if v["active"]}
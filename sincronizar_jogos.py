"""
SINCRONIZADOR AUTOMÁTICO DE JOGOS — Copa do Mundo 2026
========================================================
Esse script busca os jogos da Copa do Mundo na API gratuita football-data.org
e cadastra/atualiza automaticamente no seu bolão (na API do main.py).

COMO USAR:

1) Crie uma conta gratuita em:
   https://www.football-data.org/client/register
   (não pede cartão de crédito, é grátis pra sempre para o World Cup)

2) Você vai receber uma API Key por e-mail. Cole ela aqui embaixo na
   variável FOOTBALL_DATA_API_KEY.

3) Garanta que o seu bolão (main.py) está rodando em outra janela
   do terminal, em http://localhost:8000

4) Rode esse script:
   python sincronizar_jogos.py

O script faz duas coisas:
  a) Cadastra no bolão os jogos novos que ainda não existem lá.
  b) Para jogos que já terminaram, lança o placar final automaticamente
     (o que recalcula os pontos de todo mundo que já palpitou).

Pode rodar esse script quantas vezes quiser, quantos dias quiser —
ele não duplica jogo que já foi cadastrado.
"""

import os
import requests
from datetime import datetime, timezone

# ============================================================
# CONFIGURAÇÃO — AJUSTE AQUI
# ============================================================

# Pode colar a chave direto aqui OU configurar como variável de ambiente
# FOOTBALL_DATA_API_KEY (mais seguro, principalmente se for subir esse
# código pro GitHub).
FOOTBALL_DATA_API_KEY = os.environ.get("FOOTBALL_DATA_API_KEY", "COLE_SUA_CHAVE_AQUI")

# Se o seu bolão estiver hospedado no Render, troque para a URL pública,
# ex: "https://bolao-da-galera.onrender.com"
BOLAO_API_BASE = os.environ.get("BOLAO_API_BASE", "http://localhost:8000")

ADMIN_EMAIL = "admin@bolao.com"   # login do admin do seu bolão
ADMIN_SENHA = "admin123"          # senha do admin do seu bolão

CODIGO_COMPETICAO = "WC"  # WC = World Cup (Copa do Mundo) na football-data.org


# ============================================================
# PASSO 1: LOGIN NO BOLÃO COMO ADMIN
# ============================================================

def login_admin_bolao():
    print("Fazendo login no bolão como admin...")
    resp = requests.post(
        f"{BOLAO_API_BASE}/auth/login",
        json={"email": ADMIN_EMAIL, "senha": ADMIN_SENHA},
    )
    if resp.status_code != 200:
        raise SystemExit(
            f"ERRO: não consegui logar no bolão como admin.\n"
            f"Verifique se o main.py está rodando em {BOLAO_API_BASE}\n"
            f"Resposta: {resp.status_code} {resp.text}"
        )
    token = resp.json()["token"]
    print("Login no bolão OK.\n")
    return token


# ============================================================
# PASSO 2: BUSCAR JOGOS DA COPA NA FOOTBALL-DATA.ORG
# ============================================================

def buscar_jogos_copa():
    print(f"Buscando jogos da Copa do Mundo na football-data.org...")
    headers = {"X-Auth-Token": FOOTBALL_DATA_API_KEY}
    resp = requests.get(
        f"https://api.football-data.org/v4/competitions/{CODIGO_COMPETICAO}/matches",
        headers=headers,
    )

    if resp.status_code == 403:
        raise SystemExit(
            "ERRO: chave de API inválida ou não autorizada.\n"
            "Verifique se você colou a FOOTBALL_DATA_API_KEY corretamente."
        )
    if resp.status_code == 429:
        raise SystemExit(
            "ERRO: limite de requisições da API atingido (10 por minuto).\n"
            "Espere um minuto e rode o script de novo."
        )
    if resp.status_code != 200:
        raise SystemExit(f"ERRO ao buscar jogos: {resp.status_code} {resp.text}")

    jogos = resp.json().get("matches", [])
    print(f"Encontrados {len(jogos)} jogos na competição.\n")
    return jogos


# ============================================================
# PASSO 3: LISTAR JOGOS JÁ CADASTRADOS NO BOLÃO (pra não duplicar)
# ============================================================

def listar_jogos_existentes_no_bolao(token):
    resp = requests.get(
        f"{BOLAO_API_BASE}/jogos",
        headers={"Authorization": f"Bearer {token}"},
    )
    if resp.status_code != 200:
        raise SystemExit(f"ERRO ao listar jogos do bolão: {resp.status_code} {resp.text}")

    jogos = resp.json()
    # cria um dicionário pra busca rápida: "Brasil vs Haiti" -> dados do jogo no bolão
    existentes = {}
    for j in jogos:
        chave = f"{j['time_casa']} vs {j['time_fora']}"
        existentes[chave] = j
    return existentes


# ============================================================
# PASSO 4: CADASTRAR JOGO NOVO NO BOLÃO
# ============================================================

def cadastrar_jogo_no_bolao(token, rodada, time_casa, time_fora, data_hora_iso):
    resp = requests.post(
        f"{BOLAO_API_BASE}/jogos",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "rodada": rodada,
            "time_casa": time_casa,
            "time_fora": time_fora,
            "data_hora": data_hora_iso,
        },
    )
    if resp.status_code != 200:
        print(f"  AVISO: não consegui cadastrar {time_casa} vs {time_fora}: {resp.text}")
        return None
    return resp.json()["id"]


# ============================================================
# PASSO 5: LANÇAR RESULTADO DE JOGO JÁ FINALIZADO
# ============================================================

def lancar_resultado_no_bolao(token, jogo_id, placar_casa, placar_fora):
    resp = requests.put(
        f"{BOLAO_API_BASE}/jogos/{jogo_id}/resultado",
        headers={"Authorization": f"Bearer {token}"},
        json={"placar_casa": placar_casa, "placar_fora": placar_fora},
    )
    if resp.status_code != 200:
        print(f"  AVISO: não consegui lançar resultado do jogo {jogo_id}: {resp.text}")
        return False
    return True


# ============================================================
# CONVERSÃO DE FORMATO: football-data.org -> formato do bolão
# ============================================================

def converter_data_hora(data_iso_utc: str) -> str:
    """A football-data.org manda data em UTC (ex: '2026-06-19T21:30:00Z').
    O bolão espera ISO sem timezone. Convertemos pro horário local."""
    dt_utc = datetime.fromisoformat(data_iso_utc.replace("Z", "+00:00"))
    dt_local = dt_utc.astimezone()  # converte pro fuso horário da máquina que roda o script
    return dt_local.strftime("%Y-%m-%dT%H:%M:%S")


def mapear_rodada(matchday) -> int:
    """A football-data.org usa 'matchday' (1, 2, 3...). Usamos isso direto como rodada."""
    return matchday if matchday else 1


# ============================================================
# EXECUÇÃO PRINCIPAL
# ============================================================

def main():
    if FOOTBALL_DATA_API_KEY == "COLE_SUA_CHAVE_AQUI":
        raise SystemExit(
            "ERRO: você precisa colar sua API key da football-data.org no topo do script,\n"
            "na variável FOOTBALL_DATA_API_KEY.\n"
            "Cadastro gratuito em: https://www.football-data.org/client/register"
        )

    token = login_admin_bolao()
    jogos_copa = buscar_jogos_copa()
    jogos_no_bolao = listar_jogos_existentes_no_bolao(token)

    novos = 0
    resultados_lancados = 0
    ja_existiam = 0

    for jogo in jogos_copa:
        time_casa = jogo["homeTeam"]["name"] or "A definir"
        time_fora = jogo["awayTeam"]["name"] or "A definir"
        chave = f"{time_casa} vs {time_fora}"
        status = jogo["status"]  # SCHEDULED, FINISHED, IN_PLAY, etc.
        rodada = mapear_rodada(jogo.get("matchday"))
        data_hora = converter_data_hora(jogo["utcDate"])

        jogo_existente = jogos_no_bolao.get(chave)

        # ---- jogo ainda não está no bolão: cadastra ----
        if not jogo_existente:
            jogo_id = cadastrar_jogo_no_bolao(token, rodada, time_casa, time_fora, data_hora)
            if jogo_id:
                print(f"  + Cadastrado: {chave} ({data_hora})")
                novos += 1
                jogo_existente = {"id": jogo_id, "finalizado": False}
            else:
                continue
        else:
            ja_existiam += 1

        # ---- jogo já terminou na vida real, mas ainda não lançamos o placar: lança ----
        if status == "FINISHED" and not jogo_existente.get("finalizado"):
            placar_casa = jogo["score"]["fullTime"]["home"]
            placar_fora = jogo["score"]["fullTime"]["away"]
            if placar_casa is not None and placar_fora is not None:
                ok = lancar_resultado_no_bolao(token, jogo_existente["id"], placar_casa, placar_fora)
                if ok:
                    print(f"  ✓ Resultado lançado: {chave} {placar_casa}x{placar_fora}")
                    resultados_lancados += 1

    print("\n" + "=" * 50)
    print("SINCRONIZAÇÃO CONCLUÍDA")
    print(f"Jogos novos cadastrados:     {novos}")
    print(f"Jogos que já existiam:      {ja_existiam}")
    print(f"Resultados lançados agora:  {resultados_lancados}")
    print("=" * 50)


if __name__ == "__main__":
    main()

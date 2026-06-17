"""
BOLÃO DA GALERA — API completa em FastAPI
==========================================
Como rodar:
    pip install fastapi "uvicorn[standard]" sqlalchemy python-jose passlib bcrypt python-multipart --break-system-packages
    python main.py

Isso sobe o servidor em http://localhost:8000
A própria API já serve o frontend (static/index.html) em http://localhost:8000/

Banco de dados: SQLite (arquivo bolao.db criado automaticamente na primeira execução).
Zero configuração externa, zero custo.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr, Field
import bcrypt
from jose import JWTError, jwt

# ============================================================
# CONFIGURAÇÃO
# ============================================================

DB_PATH = os.path.join(os.path.dirname(__file__), "bolao.db")

# IMPORTANTE: em produção (Render), configure a variável de ambiente SECRET_KEY
# no painel do Render. Localmente, se não configurar nada, usa essa chave de
# desenvolvimento (só não suba isso publicamente com dados reais sem trocar).
SECRET_KEY = os.environ.get("SECRET_KEY", "chave-de-desenvolvimento-troque-em-producao-000")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24 * 7  # token dura 7 dias

# Regras de pontuação — ajuste como preferir
PONTOS_PLACAR_EXATO = 10
PONTOS_ACERTOU_VENCEDOR_E_SALDO = 5
PONTOS_ACERTOU_SO_VENCEDOR = 3
PONTOS_ERROU = 0

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False)


def hash_senha(senha: str) -> str:
    return bcrypt.hashpw(senha.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verificar_senha(senha: str, senha_hash: str) -> bool:
    return bcrypt.checkpw(senha.encode("utf-8"), senha_hash.encode("utf-8"))

app = FastAPI(title="Bolão da Galera")

# CORS liberado para qualquer origem — como é um app fechado entre amigos,
# isso é suficiente. Se quiser travar, troque allow_origins=["*"] pela URL do seu frontend.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# BANCO DE DADOS (SQLite puro, sem ORM pesado — fácil de ler e mexer)
# ============================================================

@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_db() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                email TEXT UNIQUE NOT NULL,
                senha_hash TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0,
                criado_em TEXT NOT NULL
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS jogos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rodada INTEGER NOT NULL,
                time_casa TEXT NOT NULL,
                time_fora TEXT NOT NULL,
                data_hora TEXT NOT NULL,
                placar_casa INTEGER,
                placar_fora INTEGER,
                finalizado INTEGER NOT NULL DEFAULT 0
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS palpites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
                jogo_id INTEGER NOT NULL REFERENCES jogos(id),
                placar_casa INTEGER NOT NULL,
                placar_fora INTEGER NOT NULL,
                pontos INTEGER,
                UNIQUE(usuario_id, jogo_id)
            )
        """)

        # cria (ou atualiza a senha) do usuário admin com base nas variáveis de ambiente.
        # Isso garante que, mesmo que o admin já exista, a senha sempre fica
        # sincronizada com o valor atual de ADMIN_SENHA configurado no Render.
        admin_email = os.environ.get("ADMIN_EMAIL", "admin@bolao.com")
        admin_senha = os.environ.get("ADMIN_SENHA", "admin123")
        senha_hash = hash_senha(admin_senha)

        admin_existente = db.execute(
            "SELECT id FROM usuarios WHERE email = ? AND is_admin = 1", (admin_email,)
        ).fetchone()

        if admin_existente:
            db.execute(
                "UPDATE usuarios SET senha_hash = ? WHERE id = ?",
                (senha_hash, admin_existente["id"]),
            )
        else:
            db.execute(
                "INSERT INTO usuarios (nome, email, senha_hash, is_admin, criado_em) VALUES (?, ?, ?, 1, ?)",
                ("Admin", admin_email, senha_hash, datetime.now(timezone.utc).isoformat()),
            )


init_db()


# ============================================================
# MODELOS (Pydantic) — formato dos dados que entram e saem da API
# ============================================================

class UsuarioRegistro(BaseModel):
    nome: str = Field(min_length=2, max_length=80)
    email: EmailStr
    senha: str = Field(min_length=6, max_length=72)


class UsuarioLogin(BaseModel):
    email: EmailStr
    senha: str


class JogoCriar(BaseModel):
    rodada: int
    time_casa: str
    time_fora: str
    data_hora: str  # formato ISO: "2026-06-21T18:00:00"


class ResultadoJogo(BaseModel):
    placar_casa: int = Field(ge=0, le=30)
    placar_fora: int = Field(ge=0, le=30)


class PalpiteEnviar(BaseModel):
    jogo_id: int
    placar_casa: int = Field(ge=0, le=30)
    placar_fora: int = Field(ge=0, le=30)


# ============================================================
# AUTENTICAÇÃO (JWT)
# ============================================================

def criar_token(usuario_id: int) -> str:
    expira = datetime.now(timezone.utc) + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    payload = {"sub": str(usuario_id), "exp": expira}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def usuario_atual(token: Optional[str] = Depends(oauth2_scheme)) -> sqlite3.Row:
    erro_auth = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Não autenticado. Faça login novamente.",
    )
    if not token:
        raise erro_auth
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        usuario_id = int(payload.get("sub"))
    except (JWTError, ValueError, TypeError):
        raise erro_auth

    with get_db() as db:
        usuario = db.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()
    if not usuario:
        raise erro_auth
    return usuario


def exigir_admin(usuario: sqlite3.Row = Depends(usuario_atual)) -> sqlite3.Row:
    if not usuario["is_admin"]:
        raise HTTPException(status_code=403, detail="Apenas o administrador pode fazer isso.")
    return usuario


# ============================================================
# ENDPOINTS: AUTENTICAÇÃO
# ============================================================

@app.post("/auth/register")
def registrar(dados: UsuarioRegistro):
    with get_db() as db:
        ja_existe = db.execute("SELECT id FROM usuarios WHERE email = ?", (dados.email,)).fetchone()
        if ja_existe:
            raise HTTPException(status_code=400, detail="Já existe uma conta com esse e-mail.")

        senha_hash = hash_senha(dados.senha)
        cursor = db.execute(
            "INSERT INTO usuarios (nome, email, senha_hash, criado_em) VALUES (?, ?, ?, ?)",
            (dados.nome, dados.email, senha_hash, datetime.now(timezone.utc).isoformat()),
        )
        usuario_id = cursor.lastrowid

    token = criar_token(usuario_id)
    return {"token": token, "usuario": {"id": usuario_id, "nome": dados.nome, "email": dados.email}}


@app.post("/auth/login")
def login(dados: UsuarioLogin):
    with get_db() as db:
        usuario = db.execute("SELECT * FROM usuarios WHERE email = ?", (dados.email,)).fetchone()

    erro = HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
    if not usuario:
        raise erro
    if not verificar_senha(dados.senha, usuario["senha_hash"]):
        raise erro

    token = criar_token(usuario["id"])
    return {
        "token": token,
        "usuario": {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"], "is_admin": bool(usuario["is_admin"])},
    }


@app.get("/auth/me")
def meus_dados(usuario: sqlite3.Row = Depends(usuario_atual)):
    return {"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"], "is_admin": bool(usuario["is_admin"])}


# ============================================================
# ENDPOINTS: JOGOS
# ============================================================

@app.get("/jogos")
def listar_jogos(rodada: Optional[int] = None, usuario: sqlite3.Row = Depends(usuario_atual)):
    """Lista os jogos (opcionalmente filtrados por rodada), já com o palpite do usuário logado."""
    with get_db() as db:
        if rodada is not None:
            jogos = db.execute("SELECT * FROM jogos WHERE rodada = ? ORDER BY data_hora", (rodada,)).fetchall()
        else:
            jogos = db.execute("SELECT * FROM jogos ORDER BY data_hora").fetchall()

        resultado = []
        for jogo in jogos:
            palpite = db.execute(
                "SELECT * FROM palpites WHERE usuario_id = ? AND jogo_id = ?",
                (usuario["id"], jogo["id"]),
            ).fetchone()

            jogo_comecou = datetime.fromisoformat(jogo["data_hora"]) <= datetime.now()

            resultado.append({
                "id": jogo["id"],
                "rodada": jogo["rodada"],
                "time_casa": jogo["time_casa"],
                "time_fora": jogo["time_fora"],
                "data_hora": jogo["data_hora"],
                "finalizado": bool(jogo["finalizado"]),
                "placar_casa": jogo["placar_casa"],
                "placar_fora": jogo["placar_fora"],
                "travado": jogo_comecou,  # depois desse horário não dá mais pra palpitar
                "meu_palpite": {
                    "placar_casa": palpite["placar_casa"] if palpite else None,
                    "placar_fora": palpite["placar_fora"] if palpite else None,
                    "pontos": palpite["pontos"] if palpite else None,
                } if palpite else None,
            })

    return resultado


@app.post("/jogos")
def criar_jogo(dados: JogoCriar, _admin: sqlite3.Row = Depends(exigir_admin)):
    """Só o admin pode cadastrar jogos."""
    with get_db() as db:
        cursor = db.execute(
            "INSERT INTO jogos (rodada, time_casa, time_fora, data_hora) VALUES (?, ?, ?, ?)",
            (dados.rodada, dados.time_casa, dados.time_fora, dados.data_hora),
        )
    return {"id": cursor.lastrowid, "ok": True}


@app.put("/jogos/{jogo_id}/resultado")
def lancar_resultado(jogo_id: int, dados: ResultadoJogo, _admin: sqlite3.Row = Depends(exigir_admin)):
    """
    Só o admin lança o placar real do jogo. Isso fecha o jogo e recalcula
    automaticamente os pontos de todo mundo que palpitou nesse jogo.
    """
    with get_db() as db:
        jogo = db.execute("SELECT * FROM jogos WHERE id = ?", (jogo_id,)).fetchone()
        if not jogo:
            raise HTTPException(status_code=404, detail="Jogo não encontrado.")

        db.execute(
            "UPDATE jogos SET placar_casa = ?, placar_fora = ?, finalizado = 1 WHERE id = ?",
            (dados.placar_casa, dados.placar_fora, jogo_id),
        )

        palpites = db.execute("SELECT * FROM palpites WHERE jogo_id = ?", (jogo_id,)).fetchall()
        for p in palpites:
            pontos = calcular_pontos(
                palpite_casa=p["placar_casa"], palpite_fora=p["placar_fora"],
                real_casa=dados.placar_casa, real_fora=dados.placar_fora,
            )
            db.execute("UPDATE palpites SET pontos = ? WHERE id = ?", (pontos, p["id"]))

    return {"ok": True, "palpites_recalculados": len(palpites)}


def calcular_pontos(palpite_casa: int, palpite_fora: int, real_casa: int, real_fora: int) -> int:
    """Regra de pontuação do bolão. Ajuste os valores no topo do arquivo se quiser mudar."""
    if palpite_casa == real_casa and palpite_fora == real_fora:
        return PONTOS_PLACAR_EXATO

    saldo_palpite = palpite_casa - palpite_fora
    saldo_real = real_casa - real_fora
    vencedor_palpite = (saldo_palpite > 0) - (saldo_palpite < 0)  # 1, 0 ou -1
    vencedor_real = (saldo_real > 0) - (saldo_real < 0)

    if vencedor_palpite != vencedor_real:
        return PONTOS_ERROU

    if saldo_palpite == saldo_real:
        return PONTOS_ACERTOU_VENCEDOR_E_SALDO

    return PONTOS_ACERTOU_SO_VENCEDOR


# ============================================================
# ENDPOINTS: PALPITES
# ============================================================

@app.post("/palpites")
def enviar_palpite(dados: PalpiteEnviar, usuario: sqlite3.Row = Depends(usuario_atual)):
    with get_db() as db:
        jogo = db.execute("SELECT * FROM jogos WHERE id = ?", (dados.jogo_id,)).fetchone()
        if not jogo:
            raise HTTPException(status_code=404, detail="Jogo não encontrado.")

        if datetime.fromisoformat(jogo["data_hora"]) <= datetime.now():
            raise HTTPException(status_code=400, detail="Esse jogo já começou, não dá mais pra palpitar.")

        existente = db.execute(
            "SELECT id FROM palpites WHERE usuario_id = ? AND jogo_id = ?",
            (usuario["id"], dados.jogo_id),
        ).fetchone()

        if existente:
            db.execute(
                "UPDATE palpites SET placar_casa = ?, placar_fora = ? WHERE id = ?",
                (dados.placar_casa, dados.placar_fora, existente["id"]),
            )
        else:
            db.execute(
                "INSERT INTO palpites (usuario_id, jogo_id, placar_casa, placar_fora) VALUES (?, ?, ?, ?)",
                (usuario["id"], dados.jogo_id, dados.placar_casa, dados.placar_fora),
            )

    return {"ok": True}


# ============================================================
# ENDPOINT: RANKING
# ============================================================

@app.get("/ranking")
def ranking(usuario: sqlite3.Row = Depends(usuario_atual)):
    with get_db() as db:
        linhas = db.execute("""
            SELECT
                u.id,
                u.nome,
                COALESCE(SUM(p.pontos), 0) as pontos_totais,
                COUNT(CASE WHEN p.pontos IS NOT NULL THEN 1 END) as jogos_pontuados
            FROM usuarios u
            LEFT JOIN palpites p ON p.usuario_id = u.id
            WHERE u.is_admin = 0
            GROUP BY u.id, u.nome
            ORDER BY pontos_totais DESC, jogos_pontuados DESC
        """).fetchall()

    return [
        {
            "usuario_id": linha["id"],
            "nome": linha["nome"],
            "pontos": linha["pontos_totais"],
            "jogos_pontuados": linha["jogos_pontuados"],
            "sou_eu": linha["id"] == usuario["id"],
        }
        for linha in linhas
    ]


# ============================================================
# SERVIR O FRONTEND (HTML estático)
# ============================================================

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
def home():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"mensagem": "API do Bolão rodando. Coloque seu index.html em static/ para servir o frontend aqui."}


# ============================================================
# EXECUÇÃO
# ============================================================

if __name__ == "__main__":
    import uvicorn
    porta = int(os.environ.get("PORT", 8000))
    print("\n" + "=" * 50)
    print("BOLÃO DA GALERA — API rodando")
    print(f"Acesse: http://localhost:{porta}")
    print(f"Docs interativas (Swagger): http://localhost:{porta}/docs")
    print("=" * 50 + "\n")
    uvicorn.run(app, host="0.0.0.0", port=porta)

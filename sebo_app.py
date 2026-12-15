import os
import hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path

from flask import Flask, request, jsonify, session, send_from_directory
from pymongo import MongoClient, ASCENDING
from pymongo.errors import PyMongoError
from werkzeug.security import check_password_hash

MONGO_URI = os.environ.get("MONGO_URI")
if not MONGO_URI:
    raise RuntimeError("Configure a variável MONGO_URI no Render para conectar ao mesmo MongoDB Atlas.")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or hashlib.sha256(
    ("ingredients-sebo-session:" + MONGO_URI).encode("utf-8")
).digest()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=1024 * 1024,
)

client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
db = client["meu_app_db"]
usuarios = db["usuarios"]
registros = db["sebo"]
try:
    registros.create_index([("dataHora", ASCENDING)])
except PyMongoError:
    pass

BASE_DIR = Path(__file__).resolve().parent
SEBO_DIR = BASE_DIR / "sebo"


def public_user(document):
    name = str(document.get("nome") or document.get("usuario") or "Usuário")
    return {
        "username": str(document.get("usuario", "")),
        "name": name,
        "role": str(document.get("role", "OPERACIONAL")).upper(),
        "initials": "".join(part[0] for part in name.split()[:2]).upper(),
    }


def authenticated_user():
    current = session.get("user")
    if not isinstance(current, dict) or not current.get("username"):
        return None
    username = str(current["username"]).strip().lower()
    document = usuarios.find_one({"usuario": username}, {"_id": 0, "usuario": 1, "nome": 1, "role": 1})
    if not document:
        session.clear()
        return None
    return public_user(document)


@app.get("/")
def home():
    return send_from_directory(SEBO_DIR, "index.html")

@app.get("/manifest.json")
def pwa_manifest():
    response = send_from_directory(SEBO_DIR, "manifest.json", mimetype="application/manifest+json")
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/sw.js")
def pwa_service_worker():
    response = send_from_directory(SEBO_DIR, "sw.js", mimetype="application/javascript")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.get("/healthz")
def health():
    try:
        client.admin.command("ping")
        return jsonify({"ok": True, "service": "servidor-sebo"})
    except PyMongoError:
        return jsonify({"ok": False}), 503


@app.get("/api/auth/me")
def auth_me():
    user = authenticated_user()
    if not user:
        return jsonify({"ok": False, "authenticated": False}), 401
    return jsonify({"ok": True, "authenticated": True, "user": user})


@app.post("/api/auth/login")
def auth_login():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username", data.get("usuario", ""))).strip().lower()
    password = str(data.get("password", data.get("senha", "")))
    document = usuarios.find_one({"usuario": username}) if username else None
    if not document or not check_password_hash(document.get("senha_hash", ""), password):
        return jsonify({"ok": False, "error": "Usuário ou senha inválidos."}), 401
    session.clear()
    session.permanent = True
    session["user"] = public_user(document)
    return jsonify({"ok": True, "user": session["user"]})


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/estoque")
def list_records():
    user = authenticated_user()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    documents = registros.find({}).sort([("dataRegistro", -1), ("dataHora", -1)])
    records = []
    for document in documents:
        records.append({
            "id": str(document.get("_id", "")),
            "operator": str(document.get("colaborador", "—")),
            "date": str(document.get("dataRegistro") or document.get("dataHora", ""))[:10],
            "deposit_levels_cm": {
                "deposit_1": document.get("tanque1Cm"),
                "deposit_2": document.get("tanque2Cm"),
                "deposit_3": document.get("tanque3Cm"),
            },
            "total_liters": document.get("totalLitros", 0),
            "total_kg": document.get("totalQuilos", 0),
            "tankinho_1": document.get("tanquinho1Estado", "—"),
            "tankinho_2": document.get("tanquinho2Estado", "—"),
            "beater": document.get("batedorEstado", "—"),
            "outside_stock": document.get("ibecSeboForaEstoque", ""),
            "observations": document.get("observacoes", document.get("mensagem", "")),
            "digestor_cheio": bool(document.get("digestorCheio", False)),
        })
    return jsonify({"ok": True, "records": records})


@app.post("/api/estoque")
def save_record():
    user = authenticated_user()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Dados inválidos."}), 400

    def optional_number(value):
        if value is None or str(value).strip() == "":
            return None
        try:
            number = float(value)
            return number if number >= 0 else None
        except (TypeError, ValueError):
            return None

    tankinho_values = {"cheio": 3000, "metade": 1500, "vazio": 0, "": 0}
    beater_values = {"cheio": 5000, "acima_do_meio": 4000, "meio": 2500, "abaixo_do_meio": 1500, "vazio": 0, "": 0}

    def required_number(value, field_name):
        if value is None or str(value).strip() == "":
            return 0.0
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"O campo {field_name} deve conter somente números.")
        if number < 0:
            raise ValueError(f"O campo {field_name} não pode ser negativo.")
        return number

    try:
        tank1_cm = required_number(data.get("deposit_1"), "Depósito 1")
        tank2_cm = required_number(data.get("deposit_2"), "Depósito 2")
        tank3_cm = required_number(data.get("deposit_3"), "Depósito 3")
        outside_liters = required_number(data.get("outside_volume"), "IBC ou Sebo fora do estoque")
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400

    tankinho1_state = str(data.get("tankinho_1", "")).strip().lower()
    tankinho2_state = str(data.get("tankinho_2", "")).strip().lower()
    beater_state = str(data.get("beater", "")).strip().lower()
    if tankinho1_state not in tankinho_values or tankinho2_state not in tankinho_values or beater_state not in beater_values:
        return jsonify({"ok": False, "error": "Seleção de nível inválida."}), 400

    tankinho1_liters = tankinho_values[tankinho1_state]
    tankinho2_liters = tankinho_values[tankinho2_state]
    beater_liters = beater_values[beater_state]
    total_liters = (tank1_cm * 131) + (tank2_cm * 115) + (tank3_cm * 145) + tankinho1_liters + tankinho2_liters + beater_liters + outside_liters
    total_kg = total_liters * 0.83

    record = {
        "colaborador": user["name"],
        "dataHora": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tanque1Cm": tank1_cm,
        "tanque2Cm": tank2_cm,
        "tanque3Cm": tank3_cm,
        "tanquinho1Litros": tankinho1_liters,
        "tanquinho2Litros": tankinho2_liters,
        "batedorLitros": beater_liters,
        "ibcLitros": outside_liters,
        "totalLitros": round(total_liters, 2),
        "totalQuilos": round(total_kg, 2),
        "titulo": "Registro de Estoque Diário",
        "mensagem": str(data.get("observations", "")).strip()[:2500],
        "tanquinho1Estado": str(data.get("tankinho_1", "")).strip()[:40],
        "tanquinho2Estado": str(data.get("tankinho_2", "")).strip()[:40],
        "batedorEstado": str(data.get("beater", "batedor_1"))[:40],
        "ibecSeboForaEstoque": outside_liters,
        "ibecSeboUnidade": "litros",
        "observacoes": str(data.get("observations", "")).strip()[:2500],
        "origem": "servidor-sebo",
    }
    if not data.get("date"):
        return jsonify({"ok": False, "error": "Informe a data do registro."}), 400
    try:
        record["dataRegistro"] = str(data.get("date"))[:10]
        result = registros.insert_one(record)
        record["id"] = str(result.inserted_id)
        record.pop("_id", None)
        return jsonify({"ok": True, "record": record}), 201
    except PyMongoError:
        app.logger.exception("Falha ao salvar registro de estoque na coleção sebo")
        return jsonify({"ok": False, "error": "Não foi possível salvar o registro no banco."}), 500

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))

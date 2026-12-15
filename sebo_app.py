import os
import hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path

from flask import Flask, request, jsonify, session, send_from_directory
from pymongo import MongoClient, ASCENDING
from bson import ObjectId
from bson.errors import InvalidId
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

@app.get("/icons/<path:filename>")
def pwa_icon(filename):
    return send_from_directory(SEBO_DIR, filename)


@app.get("/apple-touch-icon.png")
def apple_touch_icon():
    response = send_from_directory(SEBO_DIR, "icon-192.png", mimetype="image/png")
    response.headers["Cache-Control"] = "public, max-age=86400"
    return response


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
    documents = registros.find({}).sort("dataHora", -1)
    records = []
    tankinho_labels = {0: "vazio", 1500: "metade", 3000: "cheio"}
    beater_labels = {0: "vazio", 1500: "abaixo_do_meio", 2500: "meio", 4000: "acima_do_meio", 5000: "cheio"}
    for document in documents:
        tank1_liters = document.get("tanquinho1Litros", 0) or 0
        tank2_liters = document.get("tanquinho2Litros", 0) or 0
        beater_liters = document.get("batedorLitros", 0) or 0
        records.append({
            "id": str(document.get("_id", "")),
            "operator": str(document.get("colaborador", "—")),
            "date": str(document.get("dataHora", "")),
            "deposit_levels_cm": {
                "deposit_1": document.get("tanque1Cm"),
                "deposit_2": document.get("tanque2Cm"),
                "deposit_3": document.get("tanque3Cm"),
            },
            "total_liters": document.get("totalLitros", 0),
            "total_kg": document.get("totalQuilos", 0),
            "tankinho_1": tankinho_labels.get(tank1_liters, f"{tank1_liters} L"),
            "tankinho_2": tankinho_labels.get(tank2_liters, f"{tank2_liters} L"),
            "beater": beater_labels.get(beater_liters, f"{beater_liters} L"),
            "outside_stock": document.get("ibcLitros", 0),
            "observations": document.get("mensagem", ""),
            "title": document.get("titulo", ""),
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

    selected_date = str(data.get("date", "")).strip()
    try:
        date_part = datetime.strptime(selected_date, "%Y-%m-%d").date()
    except ValueError:
        return jsonify({"ok": False, "error": "Informe uma data válida para o registro."}), 400

    local_zone = timezone(timedelta(hours=-4))
    local_now = datetime.now(local_zone)
    record_datetime = datetime.combine(date_part, local_now.time().replace(microsecond=0), tzinfo=local_zone)
    timestamp = record_datetime.strftime("%d/%m/%Y %H:%M:%S")
    kg_value = round(total_kg, 2)
    liters_value = round(total_liters, 2)
    observations = str(data.get("observations", "")).strip()[:2000]
    message = f"Registro de Sebo: {kg_value:.2f} kg ({liters_value:.2f} L)"
    if observations:
        message += f" | Observações: {observations}"

    # Mantém o mesmo formato de documento já utilizado na coleção sebo.
    record = {
        "colaborador": user["name"],
        "dataHora": timestamp,
        "tanque1Cm": tank1_cm,
        "tanque2Cm": tank2_cm,
        "tanque3Cm": tank3_cm,
        "tanquinho1Litros": tankinho1_liters,
        "tanquinho2Litros": tankinho2_liters,
        "batedorLitros": beater_liters,
        "ibcLitros": outside_liters,
        "totalLitros": liters_value,
        "totalQuilos": kg_value,
        "titulo": f"SEBO | {user['name']} | {timestamp}",
        "mensagem": message,
    }
    try:
        result = registros.insert_one(record)
        record_id = str(result.inserted_id)
        record.pop("_id", None)
        record["id"] = record_id
        return jsonify({"ok": True, "record": record}), 201
    except PyMongoError:
        app.logger.exception("Falha ao salvar registro de estoque na coleção sebo")
        return jsonify({"ok": False, "error": "Não foi possível salvar o registro no banco."}), 500


@app.delete("/api/estoque/<record_id>")
def delete_record(record_id):
    user = authenticated_user()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    if user["role"] not in {"ADMIN", "ADMINISTRADOR", "ADM"}:
        return jsonify({"ok": False, "error": "Apenas administradores podem apagar registros."}), 403
    try:
        object_id = ObjectId(record_id)
    except (InvalidId, TypeError):
        return jsonify({"ok": False, "error": "Identificador de registro inválido."}), 400
    try:
        result = registros.delete_one({"_id": object_id})
        if result.deleted_count == 0:
            return jsonify({"ok": False, "error": "Registro não encontrado."}), 404
        return jsonify({"ok": True, "message": "Registro apagado com sucesso."})
    except PyMongoError:
        app.logger.exception("Falha ao apagar registro de estoque na coleção sebo")
        return jsonify({"ok": False, "error": "Não foi possível apagar o registro no banco."}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))

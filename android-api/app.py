"""API protegida para o app Android, ligada ao MongoDB Atlas."""

import hashlib
import hmac
import os
import re
from datetime import datetime, timedelta, timezone
from functools import wraps

from bson import ObjectId
from bson.errors import InvalidId
from flask import Flask, jsonify, request, session
from pymongo import ASCENDING, MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import check_password_hash, generate_password_hash

MONGO_URI = os.environ.get("MONGO_URI")
if not MONGO_URI:
    raise RuntimeError("Configure MONGO_URI nas variáveis do serviço Render.")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or hashlib.sha256(
    ("ingredients-android-api:" + MONGO_URI).encode("utf-8")
).digest()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=2 * 1024 * 1024,
)

client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
db = client[os.environ.get("MONGO_DATABASE", "meu_app_db")]
users = db["usuarios"]
shipments = db["carregamentos"]
notifications_collection = db["notificacoes"]
counters = db["_contadores_app"]
SENSITIVE_COLLECTIONS = {"usuarios"}

try:
    users.create_index([("usuario", ASCENDING)], unique=True)
    shipments.create_index([("id", ASCENDING)], unique=True)
    notifications_collection.create_index([("shipment_id", ASCENDING), ("created_at", ASCENDING)])
except PyMongoError:
    app.logger.exception("Não foi possível criar o índice de usuários")


def public_user(document):
    name = str(document.get("nome") or document.get("name") or document.get("usuario") or "Usuário")
    return {
        "username": str(document.get("usuario", "")),
        "name": name,
        "role": str(document.get("role", "OPERACIONAL")).upper(),
        "initials": str(document.get("initials") or "US"),
    }


def authenticated_user():
    user = session.get("user")
    return user if isinstance(user, dict) and user.get("username") else None


def login_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        if not authenticated_user():
            return jsonify({"ok": False, "error": "Não autenticado."}), 401
        return handler(*args, **kwargs)
    return wrapped


def collection_for(name):
    clean_name = str(name or "").strip()
    if not clean_name or clean_name.lower().startswith("system."):
        return None
    if clean_name.lower() in SENSITIVE_COLLECTIONS:
        return None
    return db[clean_name] if clean_name in db.list_collection_names() else None


def public_collection_names():
    return sorted(
        name for name in db.list_collection_names()
        if not name.lower().startswith("system.") and name.lower() not in SENSITIVE_COLLECTIONS
    )


def json_doc(document):
    result = {}
    for key, value in document.items():
        if key == "_id":
            result[key] = str(value)
        elif isinstance(value, datetime):
            dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            result[key] = dt.isoformat()
        else:
            result[key] = value
    return result


@app.errorhandler(PyMongoError)
def mongo_error(_error):
    app.logger.exception("Falha ao acessar MongoDB Atlas")
    return jsonify({"erro": "Não foi possível acessar o banco de dados."}), 503


@app.get("/")
def home():
    return jsonify({"service": "ingredients-android-api", "status": "online"})


@app.get("/health")
def health():
    client.admin.command("ping")
    return jsonify({"status": "ok", "database": "conectado"})


@app.get("/api/auth/session")
def auth_session():
    user = authenticated_user()
    return jsonify({"authenticated": bool(user), "user": user})


@app.post("/api/auth/login")
def auth_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Envie um objeto JSON válido."}), 400
    username = str(data.get("username", data.get("usuario", ""))).strip().lower()
    password = str(data.get("password", data.get("senha", "")))
    document = users.find_one({"usuario": username}) if username else None
    if not document or not check_password_hash(document.get("senha_hash", ""), password):
        return jsonify({"ok": False, "error": "Usuário ou senha inválidos."}), 401
    session.clear()
    session.permanent = True
    session["user"] = public_user(document)
    return jsonify({"ok": True, "user": session["user"]}), 200


@app.post("/api/auth/logout")
def auth_logout():
    session.clear()
    return jsonify({"ok": True})


@app.post("/cadastro")
def cadastro():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"erro": "Envie um objeto JSON válido."}), 400
    username = str(data.get("usuario", "")).strip().lower()
    password = str(data.get("senha", ""))
    if len(username) < 2 or len(password) < 4:
        return jsonify({"erro": "Informe usuário e senha com pelo menos 4 caracteres."}), 400
    document = {
        "usuario": username,
        "nome": str(data.get("nome") or username),
        "role": "OPERACIONAL",
        "senha_hash": generate_password_hash(password),
    }
    try:
        result = users.insert_one(document)
    except DuplicateKeyError:
        return jsonify({"erro": "Usuário já cadastrado."}), 409
    return jsonify({"id": str(result.inserted_id), "usuario": username}), 201


@app.get("/buscar/<collection_name>")
@login_required
def buscar_todos(collection_name):
    collection = collection_for(collection_name)
    if collection is None:
        return jsonify({"erro": "Coleção inválida", "colecoes_validas": public_collection_names()}), 400
    return jsonify([json_doc(document) for document in collection.find().limit(5000)]), 200


@app.get("/buscar/<collection_name>/<record_id>")
@login_required
def buscar_por_id(collection_name, record_id):
    collection = collection_for(collection_name)
    if collection is None:
        return jsonify({"erro": "Coleção inválida", "colecoes_validas": public_collection_names()}), 400
    try:
        object_id = ObjectId(record_id)
    except (InvalidId, TypeError):
        return jsonify({"erro": "ID inválido."}), 400
    document = collection.find_one({"_id": object_id})
    if not document:
        return jsonify({"erro": "Registro não encontrado."}), 404
    return jsonify(json_doc(document)), 200


@app.post("/salvar/<collection_name>")
@login_required
def salvar(collection_name):
    collection = collection_for(collection_name)
    if collection is None:
        return jsonify({"erro": "Coleção inválida", "colecoes_validas": public_collection_names()}), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({"erro": "Envie um objeto JSON válido."}), 400
    data.pop("_id", None)
    result = collection.insert_one(data)
    return jsonify({"id": str(result.inserted_id)}), 201


@app.route("/atualizar/<collection_name>/<record_id>", methods=["PUT", "PATCH"])
@login_required
def atualizar(collection_name, record_id):
    collection = collection_for(collection_name)
    if collection is None:
        return jsonify({"erro": "Coleção inválida", "colecoes_validas": public_collection_names()}), 400
    try:
        object_id = ObjectId(record_id)
    except (InvalidId, TypeError):
        return jsonify({"erro": "ID inválido."}), 400
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data:
        return jsonify({"erro": "Envie um objeto JSON válido."}), 400
    data.pop("_id", None)
    result = collection.update_one({"_id": object_id}, {"$set": data})
    if not result.matched_count:
        return jsonify({"erro": "Registro não encontrado."}), 404
    return jsonify({"mensagem": "Registro atualizado com sucesso!", "id": record_id}), 200


@app.delete("/deletar/<collection_name>/<record_id>")
@login_required
def deletar(collection_name, record_id):
    collection = collection_for(collection_name)
    if collection is None:
        return jsonify({"erro": "Coleção inválida", "colecoes_validas": public_collection_names()}), 400
    try:
        object_id = ObjectId(record_id)
    except (InvalidId, TypeError):
        return jsonify({"erro": "ID inválido."}), 400
    result = collection.delete_one({"_id": object_id})
    if not result.deleted_count:
        return jsonify({"erro": "Registro não encontrado."}), 404
    return jsonify({"mensagem": "Registro apagado com sucesso!"}), 200


def next_shipment_id():
    highest = 4200
    for document in shipments.find({}, {"id": 1}):
        try:
            highest = max(highest, int(str(document.get("id", ""))))
        except (TypeError, ValueError):
            continue
    counters.update_one({"_id": "carregamentos"}, {"$max": {"valor": highest}}, upsert=True)
    result = counters.find_one_and_update(
        {"_id": "carregamentos"}, {"$inc": {"valor": 1}},
        return_document=ReturnDocument.AFTER,
    )
    return str(result["valor"])


@app.get("/api/notifications")
@login_required
def notifications():
    items = []
    for document in notifications_collection.find().sort("created_at", -1):
        items.append({
            "id": str(document.get("_id", "")),
            "shipment_id": str(document.get("shipment_id", "")),
            "kind": str(document.get("kind", "step_completed")),
            "step_number": document.get("step_number"),
            "message": str(document.get("message", "")),
        })
    return jsonify({"ok": True, "notifications": items}), 200


@app.get("/api/programacao-carregamento")
@login_required
def programacao_carregamento():
    documents = db["programacao_carregamento"].find(
        {"ordem_pedido": {"$nin": ["", None]}},
        {"_id": 1, "ordem_pedido": 1, "produto": 1, "cliente": 1,
         "destino": 1, "data_embarque": 1},
    ).sort([("data_embarque", ASCENDING), ("ordem_pedido", ASCENDING)])
    return jsonify({"ok": True, "orders": [json_doc(item) for item in documents]}), 200


@app.get("/api/shipments")
@login_required
def list_shipments():
    include_photos = request.args.get("include_photos", "true").strip().lower() != "false"
    items = []
    for document in shipments.find().sort([("_order", ASCENDING), ("id", ASCENDING)]):
        item = json_doc(document)
        item["_server_updated_at"] = item.pop("updated_at", None)
        item.pop("_order", None)
        if not include_photos:
            item.pop("fotosChegada", None)
        items.append(item)
    latest = shipments.find_one(sort=[("updated_at", -1)])
    return jsonify({
        "ok": True,
        "updated_at": latest.get("updated_at") if latest else None,
        "shipments": items,
    }), 200


@app.post("/api/shipments/create")
@login_required
def create_shipment():
    user = authenticated_user()
    if str(user.get("role", "")).upper() == "VISITANTE":
        return jsonify({"ok": False, "error": "Usuários visitantes têm acesso somente para visualizar carregamentos."}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "Envie os dados do carregamento."}), 400
    shipment = payload.get("shipment", payload)
    if not isinstance(shipment, dict):
        return jsonify({"ok": False, "error": "Dados do carregamento inválidos."}), 400
    shipment = dict(shipment)
    shipment.pop("_id", None)
    shipment.pop("id", None)
    if not str(shipment.get("cavalo", "")).strip() or not str(shipment.get("tipo", "")).strip():
        return jsonify({"ok": False, "error": "Informe a placa do cavalo e o tipo do produto."}), 400
    photos = shipment.get("fotosChegada", [])
    if not isinstance(photos, list) or len(photos) > 3:
        return jsonify({"ok": False, "error": "Envie no máximo 3 fotos."}), 400
    if any(
        not isinstance(photo, str) or len(photo) > 500_000
        or not re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+", photo)
        for photo in photos
    ):
        return jsonify({"ok": False, "error": "Uma foto está inválida ou grande demais."}), 400
    try:
        shipment_id = next_shipment_id()
        updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        shipment.update({
            "id": shipment_id,
            "_order": shipments.count_documents({}),
            "updated_at": updated_at,
        })
        shipments.insert_one(shipment)
    except DuplicateKeyError:
        return jsonify({"ok": False, "error": "Conflito ao gerar o número do carregamento. Tente novamente."}), 409
    actor = str(user.get("name") or user.get("username") or "Usuário")
    plate = str(shipment.get("cavalo", "")).strip()
    vehicle = f" ({plate})" if plate else ""
    notification = {
        "shipment_id": shipment_id,
        "shipment_label": f"#{shipment_id}{vehicle}",
        "kind": "step_completed",
        "step_number": 1,
        "step_name": "Chegada do Veículo",
        "message": f"Carregamento #{shipment_id}{vehicle} — etapa 1, Chegada do Veículo, iniciada por {actor}.",
        "created_by": actor,
        "created_at": updated_at,
    }
    inserted = notifications_collection.insert_one(notification)
    notification["id"] = str(inserted.inserted_id)
    notification.pop("_id", None)
    return jsonify({"ok": True, "id": shipment_id, "updated_at": updated_at, "notification": notification}), 201


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))

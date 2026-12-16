"""API protegida para o app Android, ligada ao MongoDB Atlas."""

import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone
from functools import wraps

from bson import ObjectId
from bson.errors import InvalidId
from flask import Flask, jsonify, request, session
from pymongo import ASCENDING, MongoClient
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
SENSITIVE_COLLECTIONS = {"usuarios"}

try:
    users.create_index([("usuario", ASCENDING)], unique=True)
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


@app.get("/api/notifications")
@login_required
def notifications():
    return jsonify({"notifications": []}), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))

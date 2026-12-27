import os
import hmac
import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from bson import ObjectId
from bson.errors import InvalidId
from flask import Flask, request, jsonify, session, send_file
from pymongo import MongoClient, ASCENDING, ReturnDocument
from pymongo.errors import PyMongoError, DuplicateKeyError
from werkzeug.security import generate_password_hash, check_password_hash

MONGO_URI = os.environ.get("MONGO_URI")
if not MONGO_URI:
    raise RuntimeError("A variável de ambiente MONGO_URI não foi configurada.")

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or hashlib.sha256(
    ("ingredients-carregamentos-session:" + MONGO_URI).encode("utf-8")
).digest()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,
)

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "app home"
if not (WEB_DIR / "index.html").is_file():
    WEB_DIR = BASE_DIR

client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
db = client["meu_app_db"]

COLECOES_PERMITIDAS = {
    "dados_compartilhados": db["dados_compartilhados"],
    "sebo": db["sebo"],
    "farinha": db["farinha"],
    "quimicos": db["quimicos"],
    "embalagens": db["embalagens"],
}

usuarios = db["usuarios"]
carregamentos = db["carregamentos"]
contadores = db["_contadores_app"]
notificacoes = db["notificacoes"]
try:
    usuarios.create_index([("usuario", ASCENDING)], unique=True)
    carregamentos.create_index([("id", ASCENDING)], unique=True)
    notificacoes.create_index([("shipment_id", ASCENDING), ("created_at", ASCENDING)])
except PyMongoError:
    pass

ALLOWED_ROLES = {"ADM", "QUALIDADE", "OPERACIONAL", "VISITANTE"}
QUALITY_CONTROLLED_STEP_INDICES = (1, 3, 4)


def _step_array_value(document, key, index, default=None):
    values = document.get(key) if document else None
    if isinstance(values, list) and len(values) > index:
        return values[index]
    return default


def quality_controlled_step_changed(existing, incoming):
    old_step = int((existing or {}).get("currentStep", 0) or 0)
    new_step = int(incoming.get("currentStep", old_step) or 0)

    for index in QUALITY_CONTROLLED_STEP_INDICES:
        if (old_step <= index < new_step) or (new_step <= index < old_step):
            return True

        for key, default in (
            ("times", None),
            ("timestamps", None),
            ("stepNotes", ""),
        ):
            old_value = _step_array_value(existing, key, index, default)
            new_value = _step_array_value(incoming, key, index, default)
            if old_value != new_value:
                return True

        old_subinfo = (existing or {}).get("subInfo")
        new_subinfo = incoming.get("subInfo")
        if isinstance(old_subinfo, list) and isinstance(new_subinfo, list):
            if _step_array_value(existing, "subInfo", index) != _step_array_value(incoming, "subInfo", index):
                return True

    old_data = existing or {}
    for key in ("rejected", "awaitingLaudos"):
        if bool(old_data.get(key, False)) != bool(incoming.get(key, False)):
            return True
    for key in ("rejectedAt", "rejectedReason"):
        if old_data.get(key) != incoming.get(key):
            return True
    return False
USER_CREATION_GATE_PASSWORD = os.environ.get("USER_CREATION_GATE_PASSWORD")
STEP_NAMES = (
    "Chegada do Veículo",
    "Avaliação / Inspeção",
    "Carregamento (Operação)",
    "Documentação de Qualidade (CQ)",
    "Faturamento (NF-e)",
    "Liberação de Saída (Docs prontos)",
    "Saída / Veículo Liberado",
)


def criar_notificacao_carregamento(shipment_id, shipment, kind, step_number, step_name, user, reason=None):
    plate = str(shipment.get("cavalo", "")).strip()
    vehicle_label = f" ({plate})" if plate else ""
    actor = str(user.get("name") or user.get("username") or "Usuário")
    if kind == "rejected":
        message = f"Carregamento #{shipment_id}{vehicle_label} reprovado na Avaliação / Inspeção"
        if reason:
            message += f": {reason}"
    else:
        message = f"Carregamento #{shipment_id}{vehicle_label} — etapa {step_number}, {step_name}, concluída por {actor}."

    notification = {
        "shipment_id": str(shipment_id),
        "shipment_label": f"#{shipment_id}{vehicle_label}",
        "kind": kind,
        "step_number": step_number,
        "step_name": step_name,
        "message": message,
        "created_by": actor,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    result = notificacoes.insert_one(notification)
    notification["id"] = str(result.inserted_id)
    notification.pop("_id", None)
    return notification


def obter_colecao(nome: str):
    if not nome or not isinstance(nome, str):
        return None
    return COLECOES_PERMITIDAS.get(nome.strip().lower())


def converter_id(id_str: str):
    try:
        return ObjectId(id_str)
    except (InvalidId, TypeError):
        return None


def serializar_doc(doc: dict) -> dict:
    """Converte _id para string e garante serialização segura em JSON."""
    if not doc:
        return {}
    resultado = dict(doc)
    if "_id" in resultado:
        resultado["_id"] = str(resultado["_id"])
    return resultado


def resposta_colecao_invalida():
    return jsonify({
        "erro": "Coleção inválida",
        "colecoes_validas": list(COLECOES_PERMITIDAS.keys()),
    }), 400


@app.errorhandler(PyMongoError)
def tratar_erro_mongo(err):
    app.logger.exception("Falha de comunicação com MongoDB")
    return jsonify({"erro": "Erro de comunicação com o banco de dados."}), 503


@app.route("/", methods=["GET"])
def home():
    return send_file(WEB_DIR / "index.html", mimetype="text/html")


@app.route("/manifest.json", methods=["GET"])
def web_manifest():
    return send_file(WEB_DIR / "manifest.json", mimetype="application/manifest+json")


@app.route("/sw.js", methods=["GET"])
def web_service_worker():
    response = send_file(WEB_DIR / "sw.js", mimetype="application/javascript")
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.route("/health", methods=["GET"])
def health():
    client.admin.command("ping")
    return jsonify({"status": "ok", "database": "conectado"}), 200


def iniciais_usuario(nome: str) -> str:
    partes = [parte for parte in nome.strip().split() if parte]
    if not partes:
        return "US"
    if len(partes) == 1:
        return partes[0][:2].upper()
    return (partes[0][0] + partes[-1][0]).upper()


def usuario_publico(doc: dict) -> dict:
    nome = str(doc.get("nome") or doc.get("name") or doc.get("usuario") or "Usuário")
    return {
        "username": str(doc.get("usuario", "")),
        "name": nome,
        "role": str(doc.get("role", "OPERACIONAL")).upper(),
        "initials": str(doc.get("initials") or iniciais_usuario(nome)),
    }


@app.route("/api/auth/session", methods=["GET"])
def api_auth_session():
    user = usuario_autenticado()
    return jsonify({"authenticated": bool(user), "user": user}), 200


@app.route("/api/auth/login", methods=["POST"])
def api_auth_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Envie um objeto JSON válido."}), 400
    username = str(data.get("username", data.get("usuario", ""))).strip().lower()
    password = str(data.get("password", data.get("senha", "")))
    user_doc = usuarios.find_one({"usuario": username}) if username else None
    if not user_doc or not check_password_hash(user_doc.get("senha_hash", ""), password):
        return jsonify({"ok": False, "error": "Usuário ou senha inválidos."}), 401
    session.clear()
    session.permanent = True
    session["user"] = usuario_publico(user_doc)
    return jsonify({"ok": True, "user": session["user"]}), 200


@app.route("/api/auth/logout", methods=["POST"])
def api_auth_logout():
    session.clear()
    return jsonify({"ok": True}), 200


@app.route("/api/auth/users", methods=["POST"])
def api_auth_create_user():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Envie um objeto JSON válido."}), 400
    gate_password = str(data.get("gate_password", ""))
    if not USER_CREATION_GATE_PASSWORD or not hmac.compare_digest(gate_password, USER_CREATION_GATE_PASSWORD):
        return jsonify({"ok": False, "error": "Senha de liberação incorreta."}), 403

    username = str(data.get("username", "")).strip().lower()
    name = str(data.get("name", "")).strip()
    password = str(data.get("password", ""))
    role = str(data.get("role", "OPERACIONAL")).strip().upper()
    if not username or not name or len(password) < 4 or role not in ALLOWED_ROLES:
        return jsonify({"ok": False, "error": "Confira nome, usuário, função e senha (mínimo de 4 caracteres)."}), 400

    new_user = {
        "usuario": username,
        "nome": name,
        "role": role,
        "initials": iniciais_usuario(name),
        "senha_hash": generate_password_hash(password),
    }
    try:
        inserted = usuarios.insert_one(new_user)
    except DuplicateKeyError:
        return jsonify({"ok": False, "error": "Já existe um usuário com esse login."}), 409
    new_user["_id"] = str(inserted.inserted_id)
    return jsonify({"ok": True, "user": usuario_publico(new_user)}), 201


def exigir_usuario():
    user = usuario_autenticado()
    if not user:
        return None, (jsonify({"ok": False, "error": "Não autenticado."}), 401)
    return user, None


def exigir_adm():
    user, error = exigir_usuario()
    if error:
        return None, error
    if str(user.get("role", "")).strip().upper() != "ADM":
        return None, (jsonify({"ok": False, "error": "Apenas ADM pode executar esta operação."}), 403)
    return user, None


def usuario_autenticado():
    session_user = session.get("user")
    if not isinstance(session_user, dict) or not session_user.get("username"):
        return None

    username = str(session_user["username"]).strip().lower()
    account = usuarios.find_one({"usuario": username}, {"_id": 0, "usuario": 1, "role": 1})
    if not account:
        session.clear()
        return None

    user = dict(session_user)
    user["username"] = username
    user["role"] = str(account.get("role", "OPERACIONAL")).strip().upper()
    return user


def proximo_id_carregamento() -> str:
    maior_id = 4200
    for documento in carregamentos.find({}, {"id": 1}):
        try:
            maior_id = max(maior_id, int(str(documento.get("id", ""))))
        except (TypeError, ValueError):
            continue

    contadores.update_one(
        {"_id": "carregamentos"},
        {"$max": {"valor": maior_id}},
        upsert=True,
    )
    resultado = contadores.find_one_and_update(
        {"_id": "carregamentos"},
        {"$inc": {"valor": 1}},
        return_document=ReturnDocument.AFTER,
    )
    return str(resultado["valor"])


@app.route("/api/admin/users", methods=["GET"])
def api_admin_list_users():
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    if str(user.get("role", "")).strip().upper() != "ADM":
        return jsonify({"ok": False, "error": "Apenas ADM pode administrar usuários."}), 403

    documents = usuarios.find({}, {"_id": 0, "usuario": 1, "nome": 1, "role": 1}).sort("usuario", ASCENDING)
    users = [
        {
            "username": str(document.get("usuario", "")),
            "name": str(document.get("nome") or document.get("usuario") or "Usuário"),
            "role": str(document.get("role", "OPERACIONAL")).upper(),
        }
        for document in documents
    ]
    return jsonify({"ok": True, "users": users}), 200


@app.route("/api/admin/users/<username>/password", methods=["PUT"])
def api_admin_change_user_password(username):
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    if str(user.get("role", "")).strip().upper() != "ADM":
        return jsonify({"ok": False, "error": "Apenas ADM pode alterar senhas."}), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Envie um objeto JSON válido."}), 400
    password = str(data.get("password", ""))
    if len(password) < 8 or len(password) > 128:
        return jsonify({"ok": False, "error": "A nova senha deve ter entre 8 e 128 caracteres."}), 400

    normalized_username = str(username).strip().lower()
    result = usuarios.update_one(
        {"usuario": normalized_username},
        {"$set": {"senha_hash": generate_password_hash(password)}},
    )
    if result.matched_count == 0:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404
    return jsonify({"ok": True, "username": normalized_username}), 200


@app.route("/api/admin/users/<username>", methods=["DELETE"])
def api_admin_delete_user(username):
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    if str(user.get("role", "")).strip().upper() != "ADM":
        return jsonify({"ok": False, "error": "Apenas ADM pode excluir usuários."}), 403

    normalized_username = str(username).strip().lower()
    if normalized_username == user["username"]:
        return jsonify({"ok": False, "error": "Você não pode excluir a própria conta."}), 400

    target = usuarios.find_one({"usuario": normalized_username})
    if not target:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404
    if str(target.get("role", "")).strip().upper() == "ADM":
        admin_count = usuarios.count_documents({"role": {"$regex": "^ADM$", "$options": "i"}})
        if admin_count <= 1:
            return jsonify({"ok": False, "error": "Não é possível excluir o último usuário ADM."}), 409

    result = usuarios.delete_one({"usuario": normalized_username})
    if result.deleted_count == 0:
        return jsonify({"ok": False, "error": "Usuário não encontrado."}), 404
    return jsonify({"ok": True, "username": normalized_username}), 200


@app.route("/api/notifications", methods=["GET"])
def api_list_notifications():
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401

    documents = list(notificacoes.find().sort("created_at", -1))
    items = []
    for document in documents:
        items.append({
            "id": str(document.get("_id", "")),
            "shipment_id": str(document.get("shipment_id", "")),
            "shipment_label": str(document.get("shipment_label", "")),
            "kind": str(document.get("kind", "step_completed")),
            "step_number": document.get("step_number"),
            "step_name": str(document.get("step_name", "")),
            "message": str(document.get("message", "")),
            "created_by": str(document.get("created_by", "")),
            "created_at": str(document.get("created_at", "")),
        })
    return jsonify({"ok": True, "notifications": items}), 200


@app.route("/api/programacao-carregamento", methods=["GET"])
def api_programacao_carregamento():
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401

    programacoes = db["programacao_carregamento"]
    documents = programacoes.find(
        {"ordem_pedido": {"$nin": ["", None]}},
        {
            "_id": 1,
            "ordem_pedido": 1,
            "produto": 1,
            "cliente": 1,
            "destino": 1,
            "data_embarque": 1,
        },
    ).sort([("data_embarque", ASCENDING), ("ordem_pedido", ASCENDING)])

    orders = [serializar_doc(document) for document in documents]
    return jsonify({"ok": True, "orders": orders}), 200


@app.route("/api/shipments/create", methods=["POST"])
def api_create_shipment():
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    if str(user.get("role", "")).strip().upper() == "VISITANTE":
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
    photo_pattern = re.compile(r"^data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")
    if any(not isinstance(photo, str) or len(photo) > 500_000 or not photo_pattern.fullmatch(photo) for photo in photos):
        return jsonify({"ok": False, "error": "Uma foto está inválida ou grande demais."}), 400

    try:
        shipment_id = proximo_id_carregamento()
        order = carregamentos.count_documents({})
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        shipment.update({"id": shipment_id, "_order": order, "updated_at": now})
        carregamentos.insert_one(shipment)
    except DuplicateKeyError:
        return jsonify({"ok": False, "error": "Conflito ao gerar o número do carregamento. Tente novamente."}), 409

    notification = criar_notificacao_carregamento(
        shipment_id, shipment, "step_completed", 1, STEP_NAMES[0], user
    )
    return jsonify({
        "ok": True,
        "id": shipment_id,
        "updated_at": now,
        "notification": notification,
    }), 201


@app.route("/api/shipments", methods=["GET", "POST"])
def api_shipments():
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401

    if request.method == "GET":
        documents = list(carregamentos.find().sort([("_order", ASCENDING), ("id", ASCENDING)]))
        include_photos = request.args.get("include_photos", "true").strip().lower() != "false"
        shipments = []
        for document in documents:
            item = serializar_doc(document)
            item["_server_updated_at"] = item.pop("updated_at", None)
            item.pop("_order", None)
            if not include_photos:
                item.pop("fotosChegada", None)
            shipments.append(item)
        latest = carregamentos.find_one(sort=[("updated_at", -1)])
        return jsonify({"updated_at": latest.get("updated_at") if latest else None, "shipments": shipments}), 200

    if str(user.get("role", "")).strip().upper() == "VISITANTE":
        return jsonify({"ok": False, "error": "Usuários visitantes têm acesso somente para visualizar carregamentos."}), 403

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("shipments"), list):
        return jsonify({"ok": False, "error": "O campo shipments deve ser uma lista."}), 400
    incoming = payload["shipments"]
    if len(incoming) > 5000 or any(not isinstance(item, dict) or not str(item.get("id", "")).strip() for item in incoming):
        return jsonify({"ok": False, "error": "Lista de carregamentos inválida ou muito grande."}), 400

    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    versions = {}
    pending = []
    finalized_shipment_ids = set()
    for position, original in enumerate(incoming):
        item = dict(original)
        shipment_id = str(item.pop("id")).strip()
        client_version = item.pop("_server_updated_at", None)
        item.pop("_id", None)
        item.pop("updated_at", None)
        item.pop("_order", None)
        existing = carregamentos.find_one({"id": shipment_id})
        if not existing and (not str(item.get("cavalo", "")).strip() or not str(item.get("tipo", "")).strip()):
            return jsonify({"ok": False, "error": "Placa do Cavalo e Tipo do Produto são obrigatórios para novos carregamentos."}), 400
        try:
            current_step = int(item.get("currentStep", 0) or 0)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "error": "Etapa do carregamento inválida."}), 400
        if current_step >= 7:
            finalized_shipment_ids.add(shipment_id)
        if existing:
            protected_fields = ("cavalo", "ordemPedido", "carreta", "tipo", "produto", "detalheCarga", "numeroConteiner", "motorista", "transportadora", "destino", "operador")
            changed_main_fields = any(existing.get(key) != item.get(key) for key in protected_fields)
            if changed_main_fields and str(user.get("role", "")).strip().upper() != "ADM":
                return jsonify({"ok": False, "error": "Apenas ADM pode alterar os dados principais de um carregamento já criado."}), 403
        if user.get("role") not in {"ADM", "QUALIDADE"} and quality_controlled_step_changed(existing, item):
            return jsonify({"ok": False, "error": "Apenas ADM ou QUALIDADE podem alterar as etapas 2, 4 e 5."}), 403
        if existing:
            stored_data = {key: value for key, value in existing.items() if key not in {"_id", "id", "updated_at", "_order"}}
            if item == stored_data:
                if existing.get("_order") != position:
                    carregamentos.update_one(
                        {"id": shipment_id, "updated_at": existing.get("updated_at")},
                        {"$set": {"_order": position}},
                    )
                versions[shipment_id] = existing.get("updated_at")
                continue
            if client_version != existing.get("updated_at"):
                return jsonify({"ok": False, "error": f"O carregamento {shipment_id} foi alterado por outra pessoa. Recarregue os dados antes de salvar."}), 409

        item.update({"id": shipment_id, "_order": position, "updated_at": now})
        pending.append((shipment_id, client_version, existing, item))

    created_notifications = []
    for shipment_id, client_version, existing, item in pending:
        existed = bool(existing)
        selector = {"id": shipment_id, "updated_at": client_version} if existed else {"id": shipment_id}
        try:
            result = carregamentos.replace_one(selector, item, upsert=not existed)
        except DuplicateKeyError:
            return jsonify({"ok": False, "error": f"Conflito ao salvar o carregamento {shipment_id}."}), 409
        if existed and result.matched_count != 1:
            return jsonify({"ok": False, "error": f"O carregamento {shipment_id} mudou durante o salvamento. Recarregue os dados."}), 409
        versions[shipment_id] = now

        previous_step = int(existing.get("currentStep", 0) or 0) if existing else 0
        next_step = int(item.get("currentStep", previous_step) or 0)
        for step_index in range(max(0, previous_step), min(7, next_step)):
            created_notifications.append(
                criar_notificacao_carregamento(
                    shipment_id, item, "step_completed", step_index + 1,
                    STEP_NAMES[step_index], user
                )
            )

        previous_rejected = bool(existing.get("rejected", False)) if existing else False
        if not previous_rejected and bool(item.get("rejected", False)):
            created_notifications.append(
                criar_notificacao_carregamento(
                    shipment_id, item, "rejected", 2,
                    STEP_NAMES[1], user, item.get("rejectedReason")
                )
            )

    if finalized_shipment_ids:
        notificacoes.delete_many({"shipment_id": {"$in": list(finalized_shipment_ids)}})

    return jsonify({
        "ok": True,
        "saved": {"updated_at": now},
        "versions": versions,
        "notifications": created_notifications,
    }), 200



@app.route("/api/shipments/<shipment_id>", methods=["DELETE"])
def api_delete_shipment(shipment_id):
    user = usuario_autenticado()
    if not user:
        return jsonify({"ok": False, "error": "Não autenticado."}), 401
    if str(user.get("role", "")).strip().upper() != "ADM":
        return jsonify({"ok": False, "error": "Apenas ADM pode apagar carregamentos."}), 403

    shipment_id = str(shipment_id).strip()
    result = carregamentos.delete_one({"id": shipment_id})
    if result.deleted_count == 0:
        return jsonify({"ok": False, "error": "Carregamento não encontrado."}), 404
    notificacoes.delete_many({"shipment_id": shipment_id})
    return jsonify({"ok": True, "deleted_id": shipment_id}), 200

# CADASTRO: POST /cadastro com {"usuario": "...", "senha": "..."}
@app.route("/cadastro", methods=["POST"])
def cadastrar_usuario():
    user, error = exigir_adm()
    if error:
        return error
    dados = request.get_json(silent=True)
    if not dados or not isinstance(dados, dict):
        return jsonify({"erro": "Envie um objeto JSON válido"}), 400

    usuario = str(dados.get("usuario", "")).strip().lower()
    senha = str(dados.get("senha", ""))

    if not usuario or not senha:
        return jsonify({"erro": "Informe 'usuario' e 'senha'"}), 400

    novo_usuario = {
        "usuario": usuario,
        "senha_hash": generate_password_hash(senha),
    }

    try:
        resultado = usuarios.insert_one(novo_usuario)
    except DuplicateKeyError:
        return jsonify({"erro": "Usuário já cadastrado"}), 409

    return jsonify({
        "mensagem": "Usuário cadastrado com sucesso!",
        "id": str(resultado.inserted_id),
        "usuario": usuario,
    }), 201


# LOGIN: POST /login com {"usuario": "...", "senha": "..."}
@app.route("/login", methods=["POST"])
def fazer_login():
    dados = request.get_json(silent=True)
    if not dados or not isinstance(dados, dict):
        return jsonify({"erro": "Envie um objeto JSON válido"}), 400

    usuario = str(dados.get("usuario", "")).strip().lower()
    senha = str(dados.get("senha", ""))

    if not usuario or not senha:
        return jsonify({"erro": "Informe 'usuario' e 'senha'"}), 400

    doc = usuarios.find_one({"usuario": usuario})
    if not doc or not check_password_hash(doc.get("senha_hash", ""), senha):
        return jsonify({"erro": "Usuário ou senha inválidos"}), 401

    session.clear()
    session.permanent = True
    session["user"] = usuario_publico(doc)

    return jsonify({
        "mensagem": "Login realizado com sucesso!",
        "id": str(doc["_id"]),
        "usuario": doc["usuario"],
    }), 200


# 1. INSERIR: POST /salvar/sebo
@app.route("/salvar/<nome_colecao>", methods=["POST"])
def salvar_dados(nome_colecao):
    user, error = exigir_usuario()
    if error:
        return error
    colecao = obter_colecao(nome_colecao)
    if colecao is None:
        return resposta_colecao_invalida()

    dados = request.get_json(silent=True)
    if not dados or not isinstance(dados, dict):
        return jsonify({"erro": "Envie um objeto JSON válido"}), 400

    dados.pop("_id", None)
    if not dados:
        return jsonify({"erro": "O JSON não contém campos para salvar"}), 400

    resultado = colecao.insert_one(dados)
    return jsonify({
        "mensagem": f"Salvo na coleção '{nome_colecao.strip().lower()}'!",
        "id": str(resultado.inserted_id),
    }), 201


# 2. BUSCAR TODOS: GET /buscar/sebo
@app.route("/buscar/<nome_colecao>", methods=["GET"])
def buscar_dados(nome_colecao):
    user, error = exigir_usuario()
    if error:
        return error
    colecao = obter_colecao(nome_colecao)
    if colecao is None:
        return resposta_colecao_invalida()

    itens = [serializar_doc(doc) for doc in colecao.find()]
    return jsonify(itens), 200


# 3. BUSCAR UM POR ID: GET /buscar/sebo/<id>
@app.route("/buscar/<nome_colecao>/<id>", methods=["GET"])
def buscar_por_id(nome_colecao, id):
    user, error = exigir_usuario()
    if error:
        return error
    colecao = obter_colecao(nome_colecao)
    if colecao is None:
        return resposta_colecao_invalida()

    oid = converter_id(id)
    if oid is None:
        return jsonify({"erro": "ID inválido"}), 400

    doc = colecao.find_one({"_id": oid})
    if not doc:
        return jsonify({"erro": "Registro não encontrado"}), 404

    return jsonify(serializar_doc(doc)), 200


# 4. ALTERAR POR ID: PUT ou PATCH /atualizar/sebo/<id>
@app.route("/atualizar/<nome_colecao>/<id>", methods=["PUT", "PATCH"])
def atualizar_dado(nome_colecao, id):
    user, error = exigir_adm()
    if error:
        return error
    colecao = obter_colecao(nome_colecao)
    if colecao is None:
        return resposta_colecao_invalida()

    oid = converter_id(id)
    if oid is None:
        return jsonify({"erro": "ID inválido"}), 400

    dados = request.get_json(silent=True)
    if not dados or not isinstance(dados, dict):
        return jsonify({"erro": "Envie um objeto JSON válido para atualizar"}), 400

    dados.pop("_id", None)
    if not dados:
        return jsonify({"erro": "Nenhum campo para atualizar foi enviado"}), 400

    resultado = colecao.update_one({"_id": oid}, {"$set": dados})
    if resultado.matched_count == 0:
        return jsonify({"erro": "Registro não encontrado"}), 404

    doc_atualizado = colecao.find_one({"_id": oid})
    if not doc_atualizado:
        return jsonify({"mensagem": "Registro atualizado, mas não está mais disponível."}), 200

    return jsonify({
        "mensagem": "Registro atualizado com sucesso!",
        "dados": serializar_doc(doc_atualizado),
    }), 200


# 5. APAGAR POR ID: DELETE /deletar/sebo/<id>
@app.route("/deletar/<nome_colecao>/<id>", methods=["DELETE"])
def deletar_dado(nome_colecao, id):
    user, error = exigir_adm()
    if error:
        return error
    colecao = obter_colecao(nome_colecao)
    if colecao is None:
        return resposta_colecao_invalida()

    oid = converter_id(id)
    if oid is None:
        return jsonify({"erro": "ID inválido"}), 400

    resultado = colecao.delete_one({"_id": oid})
    if resultado.deleted_count == 0:
        return jsonify({"erro": "Registro não encontrado"}), 404

    return jsonify({"mensagem": "Registro apagado com sucesso!"}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)

# API para o app Android

Este serviço expõe rotas de leitura, criação, alteração e exclusão para todas as
coleções existentes no banco configurado. As rotas de dados exigem uma sessão
válida obtida pelo login do app. A coleção `usuarios` e coleções internas do
MongoDB ficam fora do CRUD genérico para proteger dados de autenticação.

## Publicar no Render

Crie um serviço Web ligado ao repositório e configure:

- **Root Directory:** `android-api`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app`
- **Environment:** `MONGO_URI` com a connection string do Atlas e `MONGO_DATABASE`
  com o nome do banco (usa `meu_app_db` se omitido).
- **Health Check Path:** `/health`

No Atlas, permita conexões de saída do Render conforme a configuração de rede do
seu projeto. Use um usuário de banco com acesso somente ao banco necessário.
Não coloque `MONGO_URI` no Android nem em arquivos versionados.

O projeto Android já usa `https://ingredients-android-api.onrender.com` como
endereço padrão da API. Se o Render atribuir outro domínio, configure
`API_BASE_URL` no Gradle do Android. Adicione esta linha ao
`Ingredients/gradle.properties`:

```properties
API_BASE_URL=https://seu-servico.onrender.com
```

`WEB_BASE_URL` continua apontando para o servidor antigo para manter a tela web
de carregamentos. Após mudar o endereço da API, sincronize o Gradle e gere uma
nova versão do app.

## Rotas

- `GET /health`
- `GET /buscar/sebo`
- `POST /salvar/sebo`
- `PUT` ou `PATCH /atualizar/sebo/<objectId>`
- `DELETE /deletar/sebo/<objectId>`
- `POST /api/auth/login` e `POST /cadastro` para compatibilidade do login atual
- As operações em coleções exigem login e usam o cookie de sessão do app.

O serviço identifica as coleções existentes dinamicamente. Coleções novas ficam
disponíveis automaticamente após serem criadas no banco. `usuarios` e nomes
`system.*` não são aceitos pelas rotas genéricas.

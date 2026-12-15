# Arquivos para o serviço Render

Copie estes arquivos para a raiz do repositório ligado ao serviço: `app.py`, `requirements.txt`, `index.html`, `manifest.json` e `sw.js`.

No Render, use o comando de instalação `pip install -r requirements.txt` e o comando de início `gunicorn app:app`. Mantenha a variável `MONGO_URI` configurada. O servidor usa a coleção MongoDB `carregamentos` e a página web chama a API no mesmo domínio.

O arquivo `index.html` é a versão completa do sistema web. Não envie `dados.json`, `usuarios.json`, `.session_secret` nem a pasta de backups.

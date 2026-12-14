"""Módulo Clips (GLPI do Grupo Tapajós) para o servidor cora-mcp.

Uso no server.py, depois de criar `mcp`:
    import clips
    clips.registrar(mcp)

Variáveis de ambiente (painel do Render):
    CLIPS_USER_TOKEN  obrigatório: "API token" de Minhas configurações > Chaves de acesso remoto
    CLIPS_APP_TOKEN   opcional: só se a TI exigir App-Token
    CLIPS_URL         opcional: padrão https://clips.grupotapajos.com.br/glpi/apirest.php
"""
import os
import re
import html
import httpx

URL = os.environ.get("CLIPS_URL", "https://clips.grupotapajos.com.br/glpi/apirest.php").rstrip("/")
_sessao = {"token": None}

STATUS = {1: "Novo", 2: "Em atendimento (atribuído)", 3: "Em atendimento (planejado)",
          4: "Pendente", 5: "Solucionado", 6: "Fechado"}
# filtros aceitos em clips_chamados -> valor do campo 12 (status) na busca do GLPI
FILTRO_STATUS = {"abertos": "notold", "nao_fechados": "notclosed", "novos": 1, "atendimento": "process",
                 "pendentes": 4, "solucionados": 5, "fechados": 6, "todos": "all"}
# id do campo de busca -> nome amigável
CAMPOS = {2: "id", 1: "titulo", 12: "status", 15: "abertura", 19: "ultima_atualizacao",
          80: "loja", 7: "categoria", 4: "requerente", 5: "tecnico", 21: "descricao"}


def _limpo(txt):
    """Tira HTML das descrições do GLPI."""
    if not isinstance(txt, str):
        return txt
    txt = html.unescape(html.unescape(txt))
    txt = re.sub(r"<br\s*/?>|</p>|</div>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    return re.sub(r"\n\s*\n+", "\n", txt).strip()


def _cabecalhos(com_sessao=True):
    h = {"Content-Type": "application/json"}
    if os.environ.get("CLIPS_APP_TOKEN"):
        h["App-Token"] = os.environ["CLIPS_APP_TOKEN"]
    if com_sessao and _sessao["token"]:
        h["Session-Token"] = _sessao["token"]
    return h


def _entrar():
    tok = os.environ.get("CLIPS_USER_TOKEN")
    if not tok:
        return {"erro": "Clips não configurado: falta CLIPS_USER_TOKEN no servidor."}
    h = _cabecalhos(com_sessao=False)
    h["Authorization"] = f"user_token {tok}"
    try:
        r = httpx.get(f"{URL}/initSession", headers=h, timeout=30)
    except httpx.HTTPError as e:
        return {"erro": f"Não alcancei o Clips a partir do servidor ({type(e).__name__}). "
                        "Pode ser bloqueio de IP/firewall da Tapajós."}
    if r.status_code != 200:
        return {"erro": r.status_code, "detalhe": r.text[:300]}
    _sessao["token"] = r.json().get("session_token")
    return {}


def _api(metodo, caminho, params=None, corpo=None):
    """Chama a API do GLPI; abre (ou reabre) a sessão sozinho."""
    for tentativa in (1, 2):
        if not _sessao["token"]:
            e = _entrar()
            if e:
                return e
        try:
            r = httpx.request(metodo, f"{URL}/{caminho.lstrip('/')}", headers=_cabecalhos(),
                              params=params, json=corpo, timeout=60)
        except httpx.HTTPError as e:
            return {"erro": f"Falha de rede falando com o Clips ({type(e).__name__})."}
        if r.status_code == 401 and tentativa == 1:  # sessão expirou
            _sessao["token"] = None
            continue
        if r.status_code >= 400:
            return {"erro": r.status_code, "detalhe": r.text[:500]}
        try:
            return r.json()
        except ValueError:
            return {"texto": r.text[:2000]}
    return {"erro": "Sessão do Clips não pôde ser renovada."}


def registrar(mcp):
    @mcp.tool()
    def clips_chamados(status: str = "abertos", texto: str = "", loja: str = "",
                       categoria: str = "", inicio: int = 0, limite: int = 100) -> dict:
        """Lista chamados do Clips (GLPI), mais antigos primeiro.
        status: abertos (padrão: novos+atendimento+pendentes), novos, pendentes, atendimento,
        solucionados, fechados, nao_fechados, todos.
        texto: trecho do título ou da descrição. loja: trecho do nome da loja/entidade.
        categoria: trecho da categoria. inicio/limite: paginação (limite máx. 500).
        Devolve total e lista com id, titulo, status, abertura, loja, categoria, descricao."""
        if status not in FILTRO_STATUS:
            return {"erro": f"status inválido; use um de {list(FILTRO_STATUS)}"}
        crit = [(12, "equals", FILTRO_STATUS[status])]
        if texto:
            crit.append((21, "contains", texto))
        if loja:
            crit.append((80, "contains", loja))
        if categoria:
            crit.append((7, "contains", categoria))
        p = []
        for i, (campo, tipo, valor) in enumerate(crit):
            if i:
                p.append((f"criteria[{i}][link]", "AND"))
            p += [(f"criteria[{i}][field]", campo), (f"criteria[{i}][searchtype]", tipo),
                  (f"criteria[{i}][value]", valor)]
        for i, campo in enumerate(CAMPOS):
            p.append((f"forcedisplay[{i}]", campo))
        limite = max(1, min(limite, 500))
        p += [("sort", 15), ("order", "ASC"), ("range", f"{inicio}-{inicio + limite - 1}")]
        d = _api("GET", "search/Ticket", params=p)
        if "erro" in d:
            return d
        itens = []
        for linha in d.get("data", []) or []:
            it = {nome: linha.get(str(campo)) for campo, nome in CAMPOS.items()}
            it["status"] = STATUS.get(it["status"], it["status"])
            it["descricao"] = _limpo(it["descricao"])
            itens.append(it)
        return {"total": d.get("totalcount", len(itens)), "retornados": len(itens),
                "inicio": inicio, "chamados": itens}

    @mcp.tool()
    def clips_chamado(id: int) -> dict:
        """Detalhe de um chamado: dados, acompanhamentos, tarefas e solução."""
        t = _api("GET", f"Ticket/{id}", params={"expand_dropdowns": "true"})
        if "erro" in t:
            return t
        t["content"] = _limpo(t.get("content"))
        t["status_nome"] = STATUS.get(t.get("status"), t.get("status"))
        saida = {"chamado": t}
        for chave, sub in (("acompanhamentos", "ITILFollowup"), ("tarefas", "TicketTask"),
                           ("solucoes", "ITILSolution")):
            s = _api("GET", f"Ticket/{id}/{sub}", params={"expand_dropdowns": "true", "range": "0-199"})
            if isinstance(s, list):
                saida[chave] = [{"id": x.get("id"), "data": x.get("date") or x.get("date_creation"),
                                 "autor": x.get("users_id"), "texto": _limpo(x.get("content"))} for x in s]
        return saida

    @mcp.tool()
    def clips_acompanhamento(id: int, texto: str, privado: bool = False) -> dict:
        """GRAVA: adiciona um acompanhamento (comentário) ao chamado. Confirmar com o usuário antes."""
        return _api("POST", "ITILFollowup", corpo={"input": {
            "itemtype": "Ticket", "items_id": id, "content": texto, "is_private": int(privado)}})

    @mcp.tool()
    def clips_atualizar(id: int, status: int = 0, categoria_id: int = 0, titulo: str = "") -> dict:
        """GRAVA: altera um chamado. status: 1 Novo, 2 Em atendimento, 4 Pendente, 5 Solucionado,
        6 Fechado. categoria_id: id vindo de clips_categorias. Só os campos informados mudam.
        Confirmar com o usuário antes."""
        campos = {}
        if status:
            if status not in STATUS:
                return {"erro": "status inválido"}
            campos["status"] = status
        if categoria_id:
            campos["itilcategories_id"] = categoria_id
        if titulo:
            campos["name"] = titulo
        if not campos:
            return {"erro": "Nada para alterar."}
        return _api("PUT", f"Ticket/{id}", corpo={"input": campos})

    @mcp.tool()
    def clips_solucionar(id: int, texto: str) -> dict:
        """GRAVA: registra a solução do chamado (ele passa a Solucionado). Confirmar antes."""
        return _api("POST", "ITILSolution", corpo={"input": {
            "itemtype": "Ticket", "items_id": id, "content": texto}})

    @mcp.tool()
    def clips_categorias() -> dict:
        """Lista as categorias de chamado do Clips (id e nome completo)."""
        d = _api("GET", "ITILCategory", params={"range": "0-999"})
        if isinstance(d, list):
            return {"categorias": [{"id": c.get("id"), "nome": c.get("completename")} for c in d]}
        return d

    @mcp.tool()
    def clips_api(metodo: str, caminho: str, params: dict | None = None, corpo: dict | None = None) -> dict:
        """Chamada livre à API REST do GLPI, para o que as outras ferramentas não cobrem
        (ex.: caminho 'getMyProfiles', 'listSearchOptions/Ticket', 'Entity', 'search/Computer').
        metodo: GET, POST ou PUT (DELETE não é permitido). POST/PUT gravam: confirmar antes."""
        metodo = metodo.upper()
        if metodo not in ("GET", "POST", "PUT"):
            return {"erro": "Método não permitido (use GET, POST ou PUT)."}
        d = _api(metodo, caminho, params=params, corpo=corpo)
        return d if isinstance(d, dict) else {"resultado": d}

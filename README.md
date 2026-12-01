# Conversa

Sistema de chat distribuído para o trabalho final de Sistemas Distribuídos.

Inclui cadastro, login, logout, conversas privadas, grupos, histórico persistente, interface responsiva, WebSockets, réplicas de autenticação e chat, balanceamento e testes de falha e carga.

## Comece aqui

É necessário Python 3.12 ou superior. O sistema usa uma única dependência de execução, `aiohttp`, com versão fixada em `requirements.txt`. Não requer Docker, Redis, Node ou WSL.

### Windows PowerShell

Abra o terminal **na pasta que contém este README**:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\executar.py --host 0.0.0.0
```

Abra **http://localhost:8000**. Para contas distintas no mesmo computador, use perfis de navegador diferentes ou janelas normal e anônima. Duas abas da mesma sessão compartilham a mesma conta.

### Linux ou macOS

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/executar.py --host 0.0.0.0
```

Ctrl+C encerra os processos iniciados. Os dados ficam em `dados/chat.sqlite3` e continuam disponíveis ao reiniciar. **Não publique `dados/` nem a chave interna.**

## Autoria

Trabalho final de Sistemas Distribuídos, CEFET-MG, 2026/1. Professora Michelle Hanne.

- Giovanna Laura Silva (20213001559)
- Thainá Martins (20223002792)

O relatório está em `docs/Relatorio_Chat_Distribuido.pdf`, e a apresentação em `docs/Apresentacao_Chat_Distribuido.pdf`.

## Arquitetura

```mermaid
flowchart TD
  B["Navegadores"] --> G["Gateway e balanceador"]
  G --> A1["Auth 1"]
  G --> A2["Auth 2"]
  G --> C1["Chat 1"]
  G --> C2["Chat 2"]
  C1 --> A1
  C2 --> A2
  A1 --> P["Persistência e eventos"]
  A2 --> P
  C1 --> P
  C2 --> P
  P --> D[("SQLite local ao serviço")]
```

Cada caixa de serviço corresponde a um processo independente, com sua própria porta TCP. As réplicas acessam o banco por HTTP; **não compartilham um arquivo SQLite em uma pasta de rede**. O mesmo código aceita URLs de outros computadores, conforme `docs/EXECUCAO_EM_DUAS_MAQUINAS.md`.

As réplicas de autenticação consultam sessões persistidas. Cada réplica de chat mantém apenas suas conexões WebSocket em memória. Uma transação grava a mensagem e seu evento. Todas as réplicas consomem o log de eventos por HTTP long polling e enviam mensagens por WebSocket aos seus clientes. O long polling aguarda uma condição e responde assim que chega um evento, sem esperar um intervalo fixo de consulta.

O balanceador alterna novas requisições e conexões entre réplicas saudáveis. Uma conexão WebSocket permanece no mesmo processo até encerrar. O navegador reconecta com atraso progressivo, busca o histórico faltante e reenvia mensagens sem ACK usando o mesmo `client_id`.

## Testes automatizados

No Windows, use `.\.venv\Scripts\python.exe` onde os exemplos abaixo usam `python`.

```bash
python -m unittest discover -s tests -v
```

Os testes de integração iniciam e encerram seu próprio cluster em portas 18000 e 19000 a 19202. Feche execuções que já usem essas portas.

Com um servidor aberto em outro terminal:

```bash
python scripts/carga.py --url http://127.0.0.1:8000 --users 100 --groups 20 --messages 5 --output resultados/carga_grupo.json
```

São **100 conexões simultâneas**, 20 grupos de cinco pessoas, 500 mensagens e 2.500 entregas esperadas, contando o remetente. O gerador inicia os 100 logins concorrentemente, mantém os 100 WebSockets abertos antes de liberar os envios e confere também o histórico. Não são necessárias 100 pessoas reais.

Para comparar uma e duas réplicas, com três repetições e ordem alternada:

```bash
python scripts/avaliar.py --runs 3 --replicas 1 2 --output-dir resultados/experimento_grupo
```

Esse comando cria clusters isolados e não depende do servidor da demonstração. A saída inclui JSON por execução, `comparacao.csv` e `resumo.json`. Não execute cargas concorrentes com esse experimento no mesmo equipamento.

O teste opcional da interface usa Chromium:

```bash
python -m pip install playwright==1.62.0
python -m playwright install chromium
python scripts/testar_interface.py resultados/interface_grupo
```

Esse teste foi executado com sucesso (Chromium via Playwright): cadastro de três usuários, conversa privada, grupo, HTML exibido como texto, histórico após recarga, layout móvel, reconexão com reenvio sem duplicata e logout, sem erros de JavaScript. Capturas e resultado em `resultados/interface/`. Se o Chromium já estiver instalado em outro caminho, informe-o em `PLAYWRIGHT_CHROMIUM`.

Um cenário adicional já medido usou 100 conexões, 20 grupos, 50 mensagens por usuário e intervalo de 0,2 segundo: 5.000 mensagens e 25.000 entregas, com todas as contagens conferidas. Para reproduzir:

```bash
python scripts/avaliar.py --runs 1 --replicas 2 --messages 50 --interval 0.2 --output-dir resultados/continua_grupo
```

## Adicionar réplicas

```bash
python scripts/executar.py --chat-replicas 4 --auth-replicas 2 --data-dir dados
```

Encerre a execução anterior antes de mudar o número de réplicas. O banco persistido é reutilizado. Não inicie dois serviços de persistência escrevendo no mesmo arquivo.

## Limites demonstrados

- A tolerância a falhas cobre réplicas da aplicação: uma de autenticação e uma de chat podem parar e as restantes atendem. Conexões na réplica que parou precisam reconectar.
- Persistência e gateway são pontos únicos de falha nesta implementação. Não há replicação automática do banco, eleição de líder ou balanceador redundante.
- Reenvio com o mesmo identificador produz uma única gravação. A entrega ao navegador depende de conexão ou recuperação do histórico. Isso não equivale a uma garantia global de entrega exatamente uma vez.
- Mensagens ainda sem confirmação ficam na memória da aba. Fechar a aba antes da confirmação pode perder esses envios. Não há fila offline persistente no navegador.
- Os testes em processos no mesmo host comprovam funcionamento e distribuição da carga. Não provam ganho linear, desempenho em múltiplas máquinas ou resistência à falha do computador inteiro.
- O log de eventos é durável e cresce com o uso. Uma implantação longa precisaria de retenção com checkpoints e gerenciamento de armazenamento.
- HTTP é adequado para a demonstração em rede privada. Uma publicação na internet exige HTTPS e configuração `COOKIE_SECURE=1`, entre outras medidas de operação. O limitador de login é local a cada réplica.

## Organização

| Caminho | Conteúdo |
| --- | --- |
| `chatdist/auth.py` | Cadastro, credenciais, sessões e revogação |
| `chatdist/chat.py` | Conversas, grupos, WebSockets e consumo de eventos |
| `chatdist/store.py` | API interna de persistência e espera por eventos |
| `chatdist/database.py` | Modelo relacional, transações e autorização por participação |
| `chatdist/gateway.py` | Proxy, verificação de saúde e round robin |
| `web/` | Interface responsiva e diagnóstico |
| `scripts/` | Inicialização, carga, comparação e teste de navegador |
| `tests/` | Testes unitários e de integração |
| `resultados/verificacao_local/` | Evidências medidas no primeiro ambiente (9 CPUs) |
| `resultados/segundo_ambiente/` | Repetição do experimento em um segundo ambiente (2 CPUs) |
| `resultados/interface/` | Teste em navegador real e capturas de tela |
| `docs/` | Relatório, apresentação e explicações |

## Documentação utilizada

- aiohttp, documentação oficial: https://docs.aiohttp.org/en/stable/web_quickstart.html
- SQLite, Write Ahead Logging: https://www.sqlite.org/wal.html
- Python, derivação de chaves com hashlib: https://docs.python.org/3/library/hashlib.html#key-derivation
- Enunciado fornecido: `SD_TP_Final_2026.pdf`, páginas 1 e 2.

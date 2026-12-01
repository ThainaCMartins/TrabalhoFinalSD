# Serviços em duas máquinas

Este roteiro é opcional e distribui também os processos de servidor. O roteiro principal já permite clientes em computadores distintos. A execução entre dois hosts depende dos endereços, do firewall e da rede utilizada.

## Topologia

| Máquina A | Máquina B |
| --- | --- |
| Persistência na porta 9000 | Autenticação 2 na porta 9102 |
| Autenticação 1 na porta 9101 | Chat 2 na porta 9202 |
| Chat 1 na porta 9201 | Navegador cliente |
| Gateway na porta 8000 | |

O banco permanece exclusivamente na máquina A. O serviço da máquina B acessa o banco por HTTP. Não coloque o SQLite em pasta de rede. A queda da máquina A inteira interrompe o serviço, porque ela hospeda a persistência e o gateway.

## Preparação

Instalem as dependências nas duas máquinas, conforme o README. Não usem `scripts/executar.py` ao mesmo tempo que os comandos deste roteiro, pois as portas coincidiriam.

Identifiquem os IPv4 reais de A e B. Nos exemplos abaixo, substituam `IP_REAL_A` e `IP_REAL_B`. Criem uma chave interna aleatória em A:

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

Os serviços dos dois computadores devem usar **a mesma chave**. Copiem essa chave somente para os terminais privados da dupla. Não a incluam no relatório, nas capturas ou no GitHub.

## Variáveis em cada terminal

Cada serviço ficará em um terminal diferente. Repitam este bloco em cada terminal, com os valores reais:

```powershell
$env:SERVICE_KEY = 'CHAVE_GERADA_PELA_DUPLA'
$env:STORE_URL = 'http://IP_REAL_A:9000'
$env:AUTH_URLS = 'http://IP_REAL_A:9101,http://IP_REAL_B:9102'
$env:CHAT_URLS = 'http://IP_REAL_A:9201,http://IP_REAL_B:9202'
```

As variáveis valem somente para o terminal em que foram definidas. Não é necessário gravá-las globalmente no Windows.

## Iniciar na ordem

Na máquina A, terminal 1, depois das variáveis:

```powershell
$env:DATABASE_PATH = 'dados\chat.sqlite3'
.\.venv\Scripts\python.exe -m chatdist.store --host 0.0.0.0 --port 9000
```

Na máquina A, terminal 2:

```powershell
$env:NODE_ID = 'auth-1'
.\.venv\Scripts\python.exe -m chatdist.auth --host 0.0.0.0 --port 9101
```

Na máquina B, terminal 1:

```powershell
$env:NODE_ID = 'auth-2'
.\.venv\Scripts\python.exe -m chatdist.auth --host 0.0.0.0 --port 9102
```

Na máquina A, terminal 3:

```powershell
$env:NODE_ID = 'chat-1'
.\.venv\Scripts\python.exe -m chatdist.chat --host 0.0.0.0 --port 9201
```

Na máquina B, terminal 2:

```powershell
$env:NODE_ID = 'chat-2'
.\.venv\Scripts\python.exe -m chatdist.chat --host 0.0.0.0 --port 9202
```

Na máquina A, terminal 4:

```powershell
.\.venv\Scripts\python.exe -m chatdist.gateway --host 0.0.0.0 --port 8000
```

O programa de cada serviço permanece aberto sem imprimir uma página de status. Verifiquem com o navegador `http://IP_REAL_A:9000/health`, `http://IP_REAL_A:9101/health`, `http://IP_REAL_B:9102/health`, `http://IP_REAL_A:9201/health` e `http://IP_REAL_B:9202/health`. É esperado JSON com `ok: true`. Rotas de dados internos exigem a chave e devem rejeitar chamadas do navegador.

## Validar

1. Abram `http://IP_REAL_A:8000` nas duas máquinas.
2. Confiram as quatro réplicas no diagnóstico.
3. Cadastrem contas distintas, conversem e criem um grupo.
4. Na máquina B, encerrem apenas o terminal do chat com Ctrl+C. Clientes devem reconectar ao chat da máquina A.
5. Reiniciem o chat B usando o mesmo bloco de variáveis e comando.
6. Executem `scripts/carga.py --url http://IP_REAL_A:8000` em um terceiro terminal e guardem o resultado em um arquivo específico da execução em duas máquinas.

Usem rede privada confiável e liberem somente as portas necessárias entre os equipamentos. Para uma demonstração simples, prefiram manter todos os serviços em uma máquina e conectar o colega como cliente. Para uma implantação pública, é necessário preparar TLS e operação da infraestrutura.

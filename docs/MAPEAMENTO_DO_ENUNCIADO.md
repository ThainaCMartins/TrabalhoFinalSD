# Requisitos e evidências

| Exigência do PDF | Implementação | Verificação |
| --- | --- | --- |
| Serviço independente de autenticação e usuário | `chatdist/auth.py` | Testes de credenciais, sessões, login e logout |
| Serviço independente de mensagens | `chatdist/chat.py` | Testes de integração HTTP e WebSocket |
| Interface responsiva | `web/` | Teste em Chromium aprovado; capturas em `resultados/interface/` |
| Comunicação push persistente | WebSocket do navegador ao gateway e chat | Recebimento sem recarga da página |
| Persistência de usuários e mensagens | SQLite no serviço `store` | Reabertura do banco e reinício do processo |
| Réplicas atualizadas | Estado durável compartilhado por API e log de eventos | Entrega a clientes ligados a nós diferentes |
| Balanceamento | Round robin e verificação de saúde no gateway | Distribuição dos 100 WebSockets e dos logins |
| Mensagens privadas | Conversa única por par de usuários | Integração entre duas réplicas e autorização |
| Mensagens para vários usuários e grupos | Grupo com nome e participantes persistidos | Fanout conferido por destinatário |
| Data e hora | UTC em cada mensagem, horário local na interface | Histórico e apresentação na interface |
| Testes unitários | `tests/test_unit.py` | 15 testes |
| Testes de integração | `tests/test_integration.py` | 6 testes |
| Pelo menos 100 usuários simultâneos e 20 grupos | `scripts/carga.py` | Barreira com 100 WebSockets antes dos envios |
| Avaliação de escalabilidade horizontal | `scripts/avaliar.py` | 1 e 2 réplicas, três execuções por configuração |
| Relatório de até dez páginas | Relatório DOCX e PDF em `docs/` | Sete páginas, com integrantes e matrículas |
| URL do código no relatório | Primeira página do relatório | https://github.com/ThainaCMartins/TrabalhoFinalSD |
| Apresentação em sala | Slides em `docs/` | Slides com notas de fala e demonstração ao vivo |

## Alcance da disponibilidade

A continuidade após falha é demonstrada para réplicas de autenticação e chat, inclusive uma falha em cada serviço ao mesmo tempo. A persistência e o gateway são únicos. O projeto não implementa continuidade após a perda dessas duas funções ou do host inteiro. Esse limite precisa ser apresentado junto dos resultados.

A comparação de processos no mesmo host verifica distribuição e capacidade do protótipo. Não constitui prova de aceleração linear entre máquinas. O enunciado não fixa um throughput ou uma latência máxima, nem exige uma tecnologia específica de banco ou broker.

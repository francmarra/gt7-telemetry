# GT7 Telemetry — Design

**Data:** 2026-10-10
**Estado:** aprovado em conversa, a aguardar revisão da spec escrita

## Objetivo

Ferramenta pessoal em Python para gravar e analisar a telemetria do Gran Turismo 7 (PS5),
usada nas próprias sessões de sim racing. Serve para enriquecer o GitHub: código próprio,
testado, com CI, README claro e uma demo que corre sem PS5.

**Sucesso (v1):**
- `gt7 record --ps5 <ip>` grava uma sessão real em Parquet;
- `gt7 app` abre uma app Streamlit que compara voltas (delta, travagens, consistência);
- `uv run gt7 app` num clone limpo funciona com uma sessão de exemplo incluída no repo;
- CI verde (lint, tipos, testes) e README com GIF, arquitetura, decisões e limitações.

**Fora de âmbito (v1):** dashboard ao vivo (fase 2), coach com LLM (fase 3 opcional),
outros jogos, multiutilizador, cloud/deploy.

## Fases

1. **Fase 1 (v1):** captura → gravação → análise pós-sessão → app Streamlit.
2. **Fase 2:** vista ao vivo — servidor WebSocket que reencaminha frames do `capture` para uma página leve.
3. **Fase 3 (opcional):** coach com LLM sobre métricas calculadas, avaliado contra voltas anotadas.

## Arquitetura

Abordagem escolhida: pacote Python modular + app Streamlit (alternativas descartadas:
arquitetura de serviços com TimescaleDB/FastAPI — infraestrutura a mais para um utilizador;
notebooks — pouco sinal de engenharia).

```
PS5 ──UDP 33740──▶ capture ──▶ recorder ──▶ sessions/*/frames.parquet
      ◀─heartbeat 33739─┘   │                        │
                            │                  analysis (DuckDB/pandas)
                            │                        │
                            └──(fase 2) live ──▶ app (Streamlit)
       replay (lê sessões gravadas) ──▶ mesma interface do capture
```

### Componentes

| Módulo | Responsabilidade | Depende de |
|---|---|---|
| `capture` | Heartbeat à PS5 (~10 s), receção UDP, desencriptação Salsa20, validação do magic, parsing para `TelemetryFrame`. Expõe só um iterador de frames. | socket, biblioteca Salsa20 |
| `replay` | Mesma interface do `capture`, a ler sessões gravadas (`raw.bin` ou `frames.parquet`). | `capture` (parser), `recorder` (formato) |
| `recorder` | Consome frames e escreve a sessão em disco por blocos; opcionalmente guarda pacotes crus. | pyarrow |
| `analysis` | Funções puras sobre DataFrames: segmentação de voltas, distância, reamostragem por distância, delta, travagens, consistência. | pandas, DuckDB |
| `app` | Streamlit: escolher sessão/voltas, gráficos sobrepostos por distância, delta, mapa da pista colorido por velocidade. | `analysis` |
| `cli` | `gt7 record --ps5 <ip>`, `gt7 replay <sessão>`, `gt7 app`. | todos |

Fronteiras: o `capture` não sabe de ficheiros; o `analysis` não sabe de rede nem de UI;
a `app` só chama o `analysis`.

### Protocolo (resumo, documentado pela comunidade)

- O cliente envia um heartbeat (`"A"`, `"B"` ou `"~"`) para a porta 33739 da PS5; a PS5 responde
  com pacotes a ~60 Hz para a porta 33740 do cliente.
- Pacotes de 296 (`A`), 316 (`B`) ou 344 (`~`) bytes, cifrados com Salsa20; o nonce deriva
  de um IV presente no próprio pacote. Depois de desencriptado, o pacote começa com o magic `G7S0`.
- Os offsets e a derivação exata da chave e do nonce são confirmados na implementação contra as
  fontes da comunidade (Nenkai, Bornhall, snipem), que são creditadas no README.

## Dados

### `TelemetryFrame` (unidades SI, convertidas no parsing)

| Grupo | Campos |
|---|---|
| Identificação | `packet_id`, `t_recv` |
| Volta | `lap`, `laps_total`, `best_lap_ms`, `last_lap_ms` |
| Dinâmica | `speed_ms`, `rpm`, `gear`, `throttle` (0–1), `brake` (0–1) |
| Posição | `pos_x`, `pos_y`, `pos_z`, `vel_x`, `vel_y`, `vel_z` |
| Carro | `car_id`, `fuel`, `fuel_capacity`, `tyre_temp_fl/fr/rl/rr` |
| Estado | `on_track`, `paused`, `loading` |

Os campos ainda desconhecidos não entram no frame; ficam preservados no `raw.bin`.

### Sessão em disco

```
sessions/<AAAA-MM-DD_HHMM>_<carro>/
  frames.parquet   # 1 linha por frame
  meta.json        # carro, data, versão do parser, nº frames/voltas, % perda, incomplete
  raw.bin          # opcional: pacotes cifrados + timestamp de receção
```

### Derivados (calculados, não gravados)

- `distance_m` dentro da volta, acumulada a partir das diferenças de posição;
- frames reamostrados a cada 1 m, para comparar voltas ponto a ponto;
- tabela de voltas: número, tempo, se é válida, se é suspeita, velocidade máxima, travagem média.

**Volta válida:** o `lap` muda, sem frames `paused`/`loading`, e o tempo calculado bate com
o `last_lap_ms` (±0,1 s). As voltas de saída e de entrada nas boxes são inválidas.
**Volta suspeita:** a distância total difere mais de 2% da mediana da sessão; não pode ser referência.

## Erros e casos limite

| Situação | Comportamento |
|---|---|
| Sem pacotes ~5 s | Mensagem "sem dados de <ip>, confirma o IP e se o GT7 está aberto"; continua a tentar. |
| `packet_id` com saltos ou fora de ordem | Fora de ordem → descarta; perdas contadas e guardadas em `meta.json`. |
| O magic não bate certo | Descarta e conta; mais de 50% de falhas → aviso de possível mudança de protocolo. |
| Tamanho inesperado | Aceita os tamanhos conhecidos; os bytes extra são ignorados. |
| Ctrl+C ou crash | Escrita por blocos (~10 s); sessão legível e marcada `incomplete`. |
| Pausa ou menus | Frames gravados; a análise ignora-os. |
| Sessão sem voltas válidas | A app mostra uma mensagem explícita. |
| Parser atualizado | A `parser_version` em `meta.json` permite repetir o parsing a partir do `raw.bin`. |

## Testes e qualidade

- **pytest, sem PS5:**
  - `capture`: fixtures `.bin` reais com valores conhecidos; round-trip de um pacote construído e cifrado à mão; pacotes corrompidos ou truncados nunca lançam exceção.
  - `analysis`: dados sintéticos com resultado conhecido (volta circular a velocidade constante; duas voltas iguais deslocadas 0,5 s → delta 0,5 s); casos de volta suspeita e de sessão sem voltas válidas.
  - Integração: `replay` da sessão de exemplo → `analysis` → as tabelas esperadas.
  - `app`: smoke test com o `streamlit.testing` (`AppTest`).
- **Ferramentas:** `uv` + `pyproject.toml` (dependências fixadas), `ruff` (lint e formatação), type hints verificados com `mypy`.
- **CI:** GitHub Actions corre lint, tipos e testes em cada push, com badge no README.
- **README:** problema numa frase + GIF; arranque rápido com a sessão de exemplo; diagrama; como funciona o protocolo e créditos; decisões (Parquet em vez de base de dados, distância em vez de tempo); limitações; roadmap.
- **Licença:** MIT.
- **Histórico:** commits pequenos e incrementais.

## Riscos

- O protocolo não é oficial e pode mudar com updates do GT7 → `raw.bin` + `parser_version` + aviso de falhas.
- Termos de utilização: só se lê telemetria que o jogo envia; o README credita o reverse engineering da comunidade.
- A sessão de exemplo é gravada pelo próprio autor (sem dados de terceiros).

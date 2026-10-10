# GT7 Telemetry — Design

**Data:** 2026-10-10
**Estado:** aprovado (foco nos pneus)

## Objetivo

Ferramenta pessoal em Python de telemetria de sim racing para o Gran Turismo 7 (PS5), **com foco
nos pneus**. Depois de cada sessão mostra, com números, onde o piloto chegou ao limite de
aderência, onde o passou e onde deixou margem, e liga isso ao tempo ganho ou perdido. Complementa
o que o piloto já sente pelo som dos pneus no jogo; não o substitui.

Serve também para enriquecer o GitHub: código próprio, testado, com CI, README claro e uma demo
que corre sem PS5.

**Sucesso (v1):**
- `gt7 record --ps5 <ip>` grava uma sessão real em Parquet e pergunta a pista e o composto
  (ou recebe-os por `--track` e `--tyres`);
- `gt7 app` abre uma app Streamlit que mostra, por volta e por curva: escorregamento de cada roda
  (bloqueios e patinagem), % do limite de aderência usada, subviragem e deriva da traseira,
  temperaturas face à janela do composto, degradação por stint e delta de tempo;
- `uv run gt7 app` num clone limpo funciona com uma sessão de exemplo incluída no repo;
- CI verde (lint, tipos, testes) e README com GIF, arquitetura, decisões e limitações.

**Fora de âmbito (v1):** análise de setup (as corridas são quase sempre com BoP, setups fixos),
reconhecimento automático da pista, dashboard ao vivo (fase 2), coach com LLM (fase 3 opcional),
outros jogos, multiutilizador, cloud/deploy.

## Fases

1. **Fase 1 (v1):** captura → gravação → análise pós-sessão focada nos pneus → app Streamlit.
2. **Fase 2:** vista ao vivo — servidor WebSocket que reencaminha frames do `capture` para uma página leve.
3. **Fase 3 (opcional):** coach com LLM sobre métricas calculadas, avaliado contra voltas anotadas.

## Arquitetura

Abordagem escolhida: pacote Python modular + app Streamlit (alternativas descartadas:
arquitetura de serviços com TimescaleDB/FastAPI — infraestrutura a mais para um utilizador;
notebooks — pouco sinal de engenharia).

```
PS5 ──UDP 33740──▶ capture ──▶ recorder ──▶ sessions/*/frames.parquet
      ◀─heartbeat 33739─┘   │                        │
                            │        analysis: laps / tyres / grip (DuckDB/pandas)
                            │                        │
                            └──(fase 2) live ──▶ app (Streamlit)
       replay (lê sessões gravadas) ──▶ mesma interface do capture
```

### Componentes

| Módulo | Responsabilidade | Depende de |
|---|---|---|
| `capture` | Heartbeat `~` à PS5 (~10 s), receção UDP, desencriptação Salsa20, validação do magic, parsing para `TelemetryFrame`. Expõe só um iterador de frames. | socket, biblioteca Salsa20 |
| `replay` | Mesma interface do `capture`, a ler sessões gravadas (`raw.bin` ou `frames.parquet`). | `capture` (parser), `recorder` (formato) |
| `recorder` | Consome frames e escreve a sessão em disco por blocos; opcionalmente guarda pacotes crus. | pyarrow |
| `analysis.laps` | Segmentação de voltas, distância, reamostragem por distância, delta de tempo, deteção de curvas. | pandas |
| `analysis.tyres` | Escorregamento longitudinal por roda, temperaturas face à janela do composto, deteção de boxes e stints, degradação por stint. | pandas, `tyres.toml` |
| `analysis.grip` | Acelerações no referencial do carro, deriva da carroçaria, índice de subviragem, envelope g-g por carro e pista, % do limite. | pandas, DuckDB |
| `app` | Streamlit: páginas Volta, Curvas, Mapa e Stints. | `analysis` |
| `cli` | `gt7 record --ps5 <ip> [--track] [--tyres]`, `gt7 replay <sessão>`, `gt7 app`. | todos |

Fronteiras: o `capture` não sabe de ficheiros; o `analysis` não sabe de rede nem de UI;
a `app` só chama o `analysis`. Todas as funções de `analysis` são puras sobre DataFrames, exceto
o carregamento do envelope em `analysis.grip`, que é o único ponto que lê várias sessões
(via DuckDB) para acumular o envelope por carro e pista.

### Configuração: `tyres.toml`

Ficheiro editável pelo utilizador com:
- a janela de temperatura de cada composto (RH, RM, RS, IM, W, …), preenchida inicialmente com
  valores aproximados da comunidade e marcados como tal;
- os limiares de bloqueio e patinagem (por omissão −0,15 e +0,15 de escorregamento).

### Protocolo (resumo, documentado pela comunidade)

- O cliente envia um heartbeat para a porta 33739 da PS5; a PS5 responde com pacotes a ~60 Hz
  para a porta 33740 do cliente. A ferramenta usa sempre o heartbeat `~` (pacote mais completo).
- Pacotes de 296 (`A`), 316 (`B`) ou 344 (`~`) bytes, cifrados com Salsa20; o nonce deriva
  de um IV presente no próprio pacote. Depois de desencriptado, o pacote começa com o magic `G7S0`.
- Dados de pneus disponíveis (4 rodas): temperatura de superfície, velocidade de rotação da roda,
  raio do pneu, altura da suspensão. **Não existem** desgaste, pressão, escorregamento nem forças
  nos pneus; não existe flag de boxes nem nome da pista.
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
| Orientação | `rot_qx`, `rot_qy`, `rot_qz`, `rot_qw`, `ang_vel_x`, `ang_vel_y`, `ang_vel_z` |
| Rodas (×4: fl/fr/rl/rr) | `tyre_temp_*`, `wheel_rps_*`, `tyre_radius_*`, `susp_height_*` |
| Comandos | `steering` (rad; só pacotes `B`/`~`, senão nulo), `tcs_active`, `asm_active` |
| Carro | `car_id`, `fuel`, `fuel_capacity` |
| Estado | `on_track`, `paused`, `loading` |

Os campos ainda desconhecidos não entram no frame; ficam preservados no `raw.bin`.

### Sessão em disco

```
sessions/<AAAA-MM-DD_HHMM>_<carro>/
  frames.parquet   # 1 linha por frame
  meta.json        # carro, pista, composto inicial, stints, data, versão do parser,
                   # nº frames/voltas, % perda, incomplete
  raw.bin          # opcional: pacotes cifrados + timestamp de receção
```

`stints` em `meta.json` é uma lista de `{primeira_volta, última_volta, composto, origem}`, com
`origem` = `detetado` ou `manual` (corrigido na app).

### Derivados (calculados, não gravados)

**Base (voltas):**
- `distance_m` dentro da volta, acumulada a partir das diferenças de posição;
- frames reamostrados a cada 1 m, para comparar voltas ponto a ponto;
- tabela de voltas: número, tempo, se é válida, se é suspeita, velocidade máxima, travagem média;
- curvas: troços onde a curvatura do traçado passa um limiar, numerados por ordem; as métricas
  abaixo também são agregadas por curva.

**Volta válida:** o `lap` muda, sem frames `paused`/`loading`, e o tempo calculado bate com
o `last_lap_ms` (±0,1 s). As voltas de entrada e de saída nas boxes são inválidas.
**Volta suspeita:** a distância total difere mais de 2% da mediana da sessão; não pode ser referência.

**Pneus:**
- **Escorregamento longitudinal por roda:** `(ω·r − v) / v`, com `ω` a velocidade de rotação da
  roda, `r` o raio do pneu e `v` a velocidade do carro. Indefinido abaixo de 3 m/s. Abaixo do
  limiar de bloqueio → bloqueio; acima do limiar de patinagem → patinagem. As unidades e o sinal
  de `wheel_rps_*` são confirmados com dados reais antes de fixar a fórmula.
- **Temperaturas:** cada roda, em cada ponto, classificada como abaixo, dentro ou acima da janela
  do composto do stint; por volta, % de distância dentro da janela.
- **Boxes e stints:** uma paragem é detetada quando o combustível sobe ou quando as 4 temperaturas
  caem de repente; as voltas de entrada e saída são marcadas inválidas. Por stint: tendência do
  tempo de volta e das temperaturas, ignorando a primeira volta de aquecimento. O composto do
  primeiro stint é o indicado ao gravar; os seguintes indicam-se na app.

**Aderência:**
- **Acelerações no referencial do carro:** derivada da velocidade, rodada pelo quaternião e suavizada.
- **Deriva da carroçaria:** ângulo entre a direção para onde o carro aponta e o vetor velocidade.
- **Índice de subviragem:** yaw rate real face ao esperado para o ângulo do volante e a velocidade.
  É relativo: a referência calibra-se nos troços de baixa aceleração lateral da própria sessão
  (o GT7 não envia distância entre eixos nem relação de direção).
- **Envelope g-g:** plano das acelerações dividido em sectores angulares; o raio de cada sector é o
  percentil 95 das voltas válidas e não suspeitas de todas as sessões com o mesmo carro e a mesma
  pista. Com uma só sessão, o envelope é marcado "provisório".
- **% do limite:** aceleração num ponto a dividir pelo raio do envelope no mesmo sector.
- O limite é uma **estimativa empírica** a partir das voltas do piloto, não o limite físico do pneu.

## App (Streamlit)

Barra lateral: sessão, volta de referência, voltas de comparação, stint.

1. **Volta:** delta de tempo por distância; por baixo, alinhados pela mesma distância,
   escorregamento das 4 rodas, % do limite, subviragem e deriva; bloqueios e patinagem marcados.
2. **Curvas:** tabela por curva com tempo perdido face à referência, % máxima do limite,
   bloqueios e patinagens, pico de subviragem; clicar numa curva faz zoom à zona dela.
3. **Mapa:** traçado colorido pela métrica escolhida (% do limite, temperatura de uma roda,
   escorregamento) e diagrama g-g da volta sobreposto ao envelope.
4. **Stints:** evolução do tempo de volta e das temperaturas, % dentro da janela; editor para
   corrigir os stints e o composto de cada um (grava em `meta.json`).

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
| Pacote sem ângulo de volante (`A`) | Subviragem "indisponível"; o resto funciona. |
| Primeira sessão de um carro numa pista | Envelope só com essa sessão, marcado "provisório". |
| Composto desconhecido ou ausente do `tyres.toml` | Temperaturas sem janela e aviso. |
| Velocidade muito baixa (boxes, arranque) | Escorregamento indefinido; fora das estatísticas. |
| Deteção de stints errada | Corrigida na página Stints. |

## Testes e qualidade

- **pytest, sem PS5:**
  - `capture`: fixtures `.bin` reais com valores conhecidos; round-trip de um pacote construído e cifrado à mão; pacotes corrompidos ou truncados nunca lançam exceção.
  - `analysis.laps`: dados sintéticos com resultado conhecido (volta circular a velocidade constante; duas voltas iguais deslocadas 0,5 s → delta 0,5 s); casos de volta suspeita e de sessão sem voltas válidas.
  - `analysis.tyres`: roda a rodar igual ao carro → escorregamento 0; roda parada com o carro em movimento → bloqueio; salto de combustível → nova paragem; temperaturas face a uma janela conhecida.
  - `analysis.grip`: curva circular de raio R à velocidade v → aceleração lateral v²/R; rotação pelo quaternião com orientações conhecidas; envelope de pontos sintéticos com raio conhecido; % do limite = 1 em cima do envelope.
  - Integração: `replay` da sessão de exemplo → `analysis` → as tabelas esperadas (voltas, pneus, aderência).
  - `app`: smoke test com o `streamlit.testing` (`AppTest`) a cada página.
- **Ferramentas:** `uv` + `pyproject.toml` (dependências fixadas), `ruff` (lint e formatação), type hints verificados com `mypy`.
- **CI:** GitHub Actions corre lint, tipos e testes em cada push, com badge no README.
- **README:** telemetria focada nos pneus numa frase + GIF; arranque rápido com a sessão de exemplo; diagrama; como funciona o protocolo e créditos; "o que dá e o que não dá para medir" (sem desgaste, pressão nem forças; limite como estimativa empírica); decisões (Parquet em vez de base de dados, distância em vez de tempo, envelope acumulado por carro e pista); limitações; roadmap.
- **Licença:** MIT.
- **Histórico:** commits pequenos e incrementais.

## Riscos

- O protocolo não é oficial e pode mudar com updates do GT7 → `raw.bin` + `parser_version` + aviso de falhas.
- Unidades e sinal de `wheel_rps_*` ambíguos na fonte → confirmados com a primeira gravação real antes de fixar a fórmula do escorregamento.
- Envelope g-g subestimado com poucas sessões → marcado "provisório"; melhora com o uso.
- Valores das janelas de temperatura são aproximações da comunidade → ficam no `tyres.toml`, editáveis.
- Termos de utilização: só se lê telemetria que o jogo envia; o README credita o reverse engineering da comunidade.
- A sessão de exemplo é gravada pelo próprio autor (sem dados de terceiros).

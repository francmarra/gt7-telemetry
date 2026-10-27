# GT7 Telemetry — Painel ao vivo (Fase 2) — Design

**Data:** 2026-10-14
**Estado:** aprovado (revisto a 2026-10-27 — ver "Decisões da revisão")
**Depende de:** fase 1 (`docs/superpowers/specs/2026-10-10-gt7-telemetry-design.md`), branch `feat/phase1`

## Decisões da revisão (2026-10-27) — prevalecem sobre o resto do texto

1. **LEDs:** o parser passa a ler `rpm_alert_min`/`rpm_alert_max` do pacote (uint16 em 0x88/0x8A) e
   o `TelemetryFrame` ganha esses 2 campos (o esquema Parquet ganha 2 colunas; sessões antigas lêem-se
   com 0; `PARSER_VERSION` → 2). LEDs entre `rpm_alert_min` e `rpm_alert_max`; se vierem a 0, usa-se a
   regra antiga (maior RPM vista, mín. 6 000, LEDs a partir de 70 %).
2. **Simulador simplificado:** sem pista nem pontos de controlo — conduz-se num plano livre e **cada
   2 km percorridos fecham uma volta** (cortar caminho é impossível por construção, e o painel não tem
   mapa para guiar o condutor). Térmica dos pneus com uma constante de aquecimento e outra de
   arrefecimento.
3. **Texto da interface em inglês** (painel, CLI e etiqueta "🔴 LIVE"), como o resto do código e a app da
   fase 1.
4. **Testes do servidor** com o uvicorn real numa porta livre e o cliente `websockets` (já instalado);
   o `TestClient` do Starlette precisa do `httpx`, que não está instalado. Declarar `starlette`,
   `uvicorn` e `websockets` no `pyproject.toml`.
5. **"À espera da PS5"** é decidido no browser (nenhum snapshot há > 2 s), sem relógio no servidor.
6. **Envelope** carregado no primeiro frame (o `car_id` só se sabe aí); `load_envelope` aceita
   `current=None`.

## Objetivo

Ver a telemetria **em tempo real** enquanto se conduz, de duas formas:

1. **Painel de corrida** num browser no monitor do PC, ao lado do ecrã da PS5 — leitura de relance,
   ~30 atualizações/s.
2. **Análise a atualizar durante a sessão** — as páginas Streamlit existentes (Lap, Corners, Map,
   Stints) mostram a sessão em curso, com voltas novas a aparecer a cada ~5 s.

Sem PS5 também tem de dar para ver e testar o painel: reproduzindo uma sessão gravada (`--demo`) ou
**conduzindo com o teclado (WASD)** num simulador simples (`--keyboard`). Os inputs do teclado são
provisórios; mais tarde troca-se a fonte (comando, PS5) sem mexer no painel.

**Sucesso:**
- `gt7 live --ps5 <ip>` grava a sessão (como `gt7 record`) **e** abre o painel em
  `http://localhost:8765` a atualizar em tempo real;
- `gt7 live --keyboard` abre o painel e deixa conduzir com W (acelerar), S (travar), A/D (virar):
  acelerador/travão, velocidade, mudança, RPM, LEDs, pneus, voltas, delta e G-G reagem;
- `gt7 live --demo <sessão>` reproduz uma sessão gravada como se fosse ao vivo;
- `gt7 app` mostra a sessão em curso como "🔴 AO VIVO" e atualiza sozinha;
- testes cobrem estado, servidor, CLI, simulador e app; CI continua verde.

**Fora de âmbito:** combustível e mapa no painel, telemóvel/tablet (só `localhost`), comando/volante
como input do simulador (fica para depois), alertas por áudio, temas configuráveis.

## Painel — layout escolhido ("Híbrido A + B")

Um só ecrã 16:9, fundo escuro, números tabulares:

```
┌──────────────────────── LEDs de troca (10) ────────────────────────┐
│ ┌──────────┐   ┌───────────────┐   ┌──────────────────────┐        │
│ │ FL    FR │   │       4       │   │   −0.214  (verde/verm.)│      │
│ │ 88°  96° │   │   187 km/h    │   │ ATUAL   1:12.4         │      │
│ │ RL    RR │   │   7 420 rpm   │   │ ÚLTIMA  1:31.882       │      │
│ │ 84°  86° │   └───────────────┘   │ MELHOR  1:31.540       │      │
│ │ slip %   │                       └──────────────────────┘        │
│ └──────────┘                                                       │
│ ┌──────── acelerador / travão · últimos 15 s ────────┐ ┌── G-G ──┐ │
│ │  ~~~~~ verde (acel.)  ~~~~~ vermelho (travão)       │ │ envelope│ │
│ └─────────────────────────────────────────────────────┘ │ + ponto │ │
│                                                         │ 94 %    │ │
└─────────────────────────────────────────────────────────┴─────────┘
```

- **Metade de cima (estilo volante F1):** LEDs de troca, 4 caixas de pneu coloridas pela janela do
  composto (azul frio / verde ok / vermelho quente; cinzento se o composto não tiver janela) com
  temperatura e slip, mudança grande + velocidade + RPM, delta grande (verde a ganhar, vermelho a
  perder) e tempos atual/última/melhor.
- **Metade de baixo (estilo pit wall):** traço a rolar de acelerador e travão dos últimos 15 s;
  G-G com o ponto atual, rasto curto e o **envelope de aderência do carro/pista** (das sessões
  anteriores), com "% da aderência usada".
- Canto: % de pacotes perdidos (amarelo > 5 %) e fonte (`PS5` / `DEMO` / `TECLADO`).

Diferenciação face ao mercado (SimHub, Apex Dash GT7, EzioDash, gt7dashboard): pneus pela janela
real do composto e G-G sobre o envelope histórico do próprio piloto.

## Arquitetura

```
              ┌── PS5: Capture (UDP) ──────────┐
 fonte ──────▶│── DEMO: ReplaySource (sessão)  │──▶ frames ──┬─▶ SessionWriter (só PS5; blocos 2 s)
              └── TECLADO: KeyboardSim ◀─ WASD ┘             │
                                  ▲                          ├─▶ LiveState.update(frame) ─▶ snapshot
                                  │                          │
                                  └──── /ws (inputs) ◀── browser ◀── /ws (snapshots ~30 Hz) ◀── LiveServer
 sessão em curso (frames.parts/) ──▶ app Streamlit (st.fragment run_every=5) ──▶ "🔴 AO VIVO"
```

### Componentes novos — `src/gt7telemetry/live/`

| Ficheiro | Responsabilidade | Depende de |
|---|---|---|
| `state.py` | `LiveState`: só cálculos, sem rede nem relógio próprio. `update(frame)` e `snapshot() -> dict` (JSON). Calcula LEDs, tempos, delta, estado dos pneus, slip, G no referencial do carro e % do envelope. | `analysis`, `config` |
| `sources.py` | Interface comum de fonte de frames (`Iterator[TelemetryFrame]` + `stats` + `close()`); adaptador da `Capture` existente e `ReplaySource` (lê uma sessão gravada e entrega os frames ao ritmo original, em ciclo). | `capture`, `replay` |
| `keyboard_sim.py` | `KeyboardSim`: simulador simples a 60 Hz conduzido por W/S/A/D (ver abaixo). Produz `TelemetryFrame` válidos. | `capture.frame` |
| `server.py` | `LiveServer`: Starlette + uvicorn numa thread. `GET /` → página; `WS /ws` → envia snapshots, recebe inputs do teclado. Guarda só o snapshot mais recente. | starlette, uvicorn |
| `static/dashboard.html`, `dashboard.js`, `dashboard.css` | Layout híbrido em HTML + canvas, sem framework. Guarda o histórico de 15 s do lado do browser. Religa sozinho. Em modo teclado, envia o estado de W/A/S/D. | — |

Alterações em código existente:
- `cli.py`: comando `live` (argumentos do `record` + `--port` (8765), `--no-browser`, `--demo <sessão>`,
  `--keyboard`; `--ps5`, `--demo` e `--keyboard` são mutuamente exclusivos). Erro claro e código 1
  quando uma porta está ocupada (também no `record`).
- `recorder/writer.py`: `chunk_seconds` passa a ser escolhido pelo chamador (`live` usa 2 s; `record`
  mantém 10 s). Já é parâmetro — só muda o valor passado.
- `app/main.py` e vistas: deteção de sessão em curso (`frames.parts/` sem `frames.parquet`),
  etiqueta "🔴 AO VIVO", `st.fragment(run_every=5)` só para essa sessão, chave de cache que inclui
  o estado dos blocos parciais (resolve o minor "cache não invalida"), `st.error` em vez de traceback.
- `pyproject.toml`: declarar `starlette` e `uvicorn` (já instalados via Streamlit 1.65; sem downloads
  novos).

### Cálculos do `LiveState`

- **LEDs:** 10 LEDs entre 70 % e 100 % do limite de rotação; todos vermelhos no limite. O
  `TelemetryFrame` não guarda o limite de rotação, por isso o limite é a maior RPM vista na sessão
  (mínimo 6 000) — o esquema Parquet da fase 1 não muda.
- **Tempos:** volta atual pelo relógio de pacotes (`packet_clock`, imune ao jitter do Wi-Fi); última e
  melhor quando `lap` muda. Só voltas válidas (mesma regra do `lap_table`) podem ser a melhor.
- **Delta:** distância percorrida na volta atual (integração da velocidade, como `add_distance`) →
  tempo da melhor volta à mesma distância (melhor volta guardada reamostrada por metro, como
  `resample_lap`) → `delta = t_atual − t_melhor`. Sem melhor volta → `None` ("—").
- **Pneus:** estado `cold` / `ok` / `hot` pela janela do composto (`TyreConfig`); `None` se não houver
  janela. Slip por roda como em `analysis.tyres.add_slip`.
- **G-G:** aceleração no referencial do carro (mesma rotação por quaternião de `analysis.grip`),
  suavizada; `% envelope` = `Envelope.limit_fraction`. Envelope carregado uma vez no arranque com
  `load_envelope` (mesmo carro e pista); ausente → só o ponto, "envelope provisório".
- **Fora de pista** (`on_track` falso, `paused`, `loading`): snapshot marcado como inativo (painel
  esbatido, delta congelado). **Restart** (`lap` desce): descarta a volta atual, mantém a melhor.

### Simulador de teclado (`--keyboard`)

Fonte provisória para testar o painel sem PS5. O browser captura `keydown`/`keyup` de W, A, S, D e
envia `{"w":bool,"a":bool,"s":bool,"d":bool}` pelo `/ws` sempre que mudam. O `KeyboardSim` corre a
60 Hz:

- **Inputs:** acelerador e travão sobem até 1 em ~0,15 s com a tecla carregada e descem em ~0,1 s
  quando se larga (teclas digitais → valores analógicos plausíveis no traço). A/D movem a direção
  até ±1 com o mesmo tipo de rampa e voltam ao centro.
- **Carro:** modelo de bicicleta simples. Força de tração pela mudança, travagem, arrasto
  aerodinâmico; caixa automática (6 mudanças, sobe a ~95 % do limite, desce a ~55 %); RPM a partir da
  velocidade e da mudança; limite de aderência ~1,3 G combinado (círculo de atrito) — acima disso o
  carro escorrega (slip das rodas sobe).
- **Pista:** circuito virtual fechado de ~2 km; posição, velocidade e quaternião coerentes. Ao fechar
  a volta incrementa `lap` e preenche `last_lap_ms`/`best_lap_ms`. Uma volta só conta se o carro
  tiver passado pelos 3 pontos de controlo do circuito, por ordem (cortar caminho não fecha a volta).
- **Pneus:** temperatura sobe com slip e carga lateral, arrefece com o ar; começa frio (~40 °C) para
  se ver a passagem azul → verde → vermelho.
- Frames com `car_id = 0`, pista `keyboard-sim`, composto `RM`. **Não grava** sessões (não polui o
  envelope real). Sem envelope histórico → o G-G mostra um envelope fixo de 1,3 G.

A troca de inputs mais tarde (comando/volante, ou só a PS5) é trocar a fonte em `sources.py`; o
painel e o `LiveState` não mudam.

### Fluxo do `gt7 live`

1. Escolhe a fonte (`--ps5`, `--demo` ou `--keyboard`); com PS5 pergunta pista e composto como o
   `record`.
2. Arranca o `LiveServer` numa thread e, sem `--no-browser`, abre `http://localhost:8765`.
3. Ciclo principal: para cada frame → `writer.add` (só PS5) → `state.update` → a cada ~33 ms publica
   `state.snapshot()` no servidor.
4. Ctrl+C → fecha servidor, fonte e writer, por esta ordem; a sessão fica gravada como no `record`.

## Erros e casos-limite

| Situação | Comportamento |
|---|---|
| Porta 33740 ou 8765 ocupada | Mensagem "porta X ocupada — outro `gt7` a correr?" e código 1, sem traceback |
| PS5 não envia nada | Painel mostra "à espera da PS5…" e segundos desde o último pacote |
| Pacotes perdidos / magic errado | Painel usa o último frame válido; % perdidos no canto (amarelo > 5 %) |
| GT7 relançado (contador a zero) | Já tratado na captura; `LiveState` faz reset ao tempo da volta |
| WebSocket cai | Browser religa a cada 1 s com aviso "desligado" |
| Browser lento | Servidor envia só o snapshot mais recente, descarta os antigos |
| Vários separadores | Todos recebem (broadcast); em `--keyboard` o último input recebido manda |
| Primeira volta / nenhuma válida | Delta "—" |
| Menu, pausa, box, loading | Painel esbatido, delta congelado |
| Restart | Descarta a volta atual, mantém a melhor |
| Composto sem janela | Pneus a cinzento, só com o valor |
| Ctrl+C | Fecha servidor → fonte → writer; sessão gravada |
| Análise falha a meio na app | `st.error` curto; tenta outra vez na atualização seguinte |
| Sessão termina | Etiqueta "AO VIVO" sai, atualização automática para |

## Testes

Padrão da fase 1: pytest, TDD, frames sintéticos de `tests/helpers/synth.py`, sem PS5.

- `tests/test_live_state.py`: LEDs proporcionais e todos vermelhos no limite; tempos quando `lap`
  muda; delta numa volta 1 s mais lenta de forma uniforme ≈ +0,5 s a meio e ≈ +1,0 s no fim; sem
  melhor volta → `None`; volta inválida nunca é a melhor; pneus `cold`/`ok`/`hot`/`None`; ponto na
  fronteira do envelope ≈ 100 %; restart, menu e pausa; reset do contador.
- `tests/test_keyboard_sim.py`: W aumenta velocidade e RPM; S trava até parar; caixa sobe e desce;
  A/D geram G lateral com o sinal certo; acima do limite o slip sobe; temperaturas sobem com slip e
  descem em reta; dar a volta ao circuito incrementa `lap` e preenche os tempos; os frames têm todos
  os campos e passam no `LiveState` sem erro; rampas dos inputs (0 → 1 em ~0,15 s).
- `tests/test_live_server.py` (`TestClient` do Starlette): `GET /` devolve o HTML; `/ws` recebe
  snapshots com o esquema esperado; 100 publicações sem leitura → o cliente recebe só o último;
  cliente que desliga não afeta os outros; mensagem de input WASD chega à fonte de teclado.
- `tests/test_cli.py` (alargado): `live` no parser, fontes mutuamente exclusivas; porta ocupada →
  mensagem e código 1 (também `record`); integração com fonte falsa → sessão gravada (PS5) e
  `LiveState` alimentado; `--keyboard`/`--demo` não gravam.
- `tests/test_app.py` (alargado): sessão só com `frames.parts/` aparece como "AO VIVO" e as quatro
  páginas renderizam; bloco parcial corrompido → `st.error`, sem exceção.
- **Verificação manual:** desenho em canvas — `gt7 live --keyboard`, conduzir com WASD, captura de ecrã.
  O `--demo`/`--keyboard` servem também para gravar o `docs/demo.gif` (Task 19) sem PS5.

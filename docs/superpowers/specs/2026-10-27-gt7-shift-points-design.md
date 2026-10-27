# GT7 Telemetry — Pontos de troca ideais por carro — Design

**Data:** 2026-10-27
**Estado:** aprovado em conversa; aguarda revisão da spec escrita
**Depende de:** fase 2 (`docs/superpowers/specs/2026-10-14-gt7-live-dashboard-design.md`), branch `feat/phase1`

## Objetivo

Os LEDs do painel ao vivo ficam **todos azul fluorescente** no rpm ideal para passar para a mudança
seguinte — calculado **por carro** (e por versão de BoP H/M/L) a partir das sessões gravadas pelo
próprio piloto, não a partir do aviso genérico do jogo.

**Porquê aprender com os dados:** não existe tabela pública de rpm ideal por carro para o GT7. O GT
ENG!NE tem specs dos Gr.3 com BoP High/Mid/Low (potência, binário, peso) mas as páginas de "Optimal
Upshift RPM" e de dino são do GT Sport; no GTPlanet a comunidade pede esses dados para o GT7 sem
resposta. Um teste rápido com a primeira sessão real (Spa, Gr.3, car 3531) mostrou que os dados chegam:
2→3 ≈ 7 350 rpm, 4→5 ≈ 6 850 rpm.

**Sucesso:**
- `gt7 live --ps5 <ip> --bop M` imprime no arranque os pontos de troca aprendidos para aquele carro e
  BoP (ou que não há dados) e os LEDs ficam azuis nesses rpm;
- com os dados reais de 2026-10-27, os pontos calculados batem com o teste rápido (±150 rpm onde havia
  sobreposição);
- sem dados suficientes, nada parte: usa-se o aviso do jogo (`rpm_alert_min`), como hoje;
- testes com curvas de motor sintéticas conhecidas; CI verde.

**Fora de âmbito:** aprender durante a sessão; página na app; distinguir afinações (setups) do mesmo
carro (relações de caixa diferentes) — limitação conhecida; tração (patinar em 1.ª) — o cálculo assume
o motor como limite.

## Dados e BoP

- `gt7 record` e `gt7 live` ganham `--bop {H,M,L}` (opcional). Guardado em `meta.json` como
  `bop: "H" | "M" | "L" | null`. Sessões antigas/sem BoP = `null` ("qualquer BoP").
- Sessões usadas para aprender, por esta ordem (a primeira que tiver sessões ganha):
  1. mesmo `car_id` e mesmo BoP;
  2. mesmo `car_id`, qualquer BoP (inclui `null`);
  3. nenhuma → aviso do jogo.
  Só sessões terminadas (`frames.parquet`), as **20 mais recentes**. A CLI diz qual regra foi usada.
- Em `--keyboard` não há aprendizagem (o simulador não tem curva de motor real); em `--demo` usa-se o
  `car_id` e o BoP da sessão reproduzida.

## Cálculo — `src/gt7telemetry/analysis/shift.py` (funções puras)

**Amostras úteis:** acelerador ≥ 0,98, travão 0, |G lateral| < 0,3, velocidade > 8 m/s, mudança igual
há ≥ 0,3 s (sem trocas recentes), `on_track`, sem pausa. Aceleração longitudinal do carro
(`add_body_accel`) + correção da inclinação `vel_y / speed` (em g).

**Relação de cada mudança:** `k_g = mediana(rpm / speed_ms)` nessas amostras (rpm por m/s).

**Curva do motor partilhada** — mínimo-quadrados linear (`numpy.linalg.lstsq`):

```
a_i · G  =  k_g(i) · F(rpm_i)  −  c2 · v_i²  −  c0
```

`F(rpm)` linear por troços em nós de 250 rpm (interpolação entre os dois nós vizinhos); `c2`, `c0`
arrasto e resistência ao rolamento, comuns. Nós com menos de 30 amostras ficam sem valor.

**Ponto de troca da mudança g → g+1:** o menor rpm `r` (passo 25 rpm) em que, à mesma velocidade
`v = r / k_g`, `k_{g+1} · F(r · k_{g+1}/k_g) ≥ k_g · F(r)`. Se não acontecer até ao limite
(`rpm_alert_max`, ou o maior rpm visto), o ponto é o limite. Se `F` não estiver definida em algum rpm
necessário, ou o ajuste for instável (`F` ≤ 0 nalgum nó usado, ou menos de 2 mudanças com dados), o
ponto dessa mudança é `None`.

**Interface:**
- `fit_engine(frames: pd.DataFrame) -> EngineFit | None` — `EngineFit(rpm_nodes, force, ratios: dict[int, float], c2, c0)`.
- `shift_points(fit: EngineFit, rev_limit: float) -> dict[int, float | None]` — chave = mudança de origem.
- `learn_shift_points(roots, car_id, bop) -> tuple[dict[int, float | None], str]` — escolhe sessões
  (regras acima), lê-as e devolve os pontos e uma descrição da origem (para a CLI).

## Painel ao vivo

- `gt7 live` calcula os pontos no arranque do primeiro frame (como o envelope: precisa do `car_id`) e
  imprime, por exemplo: `shift points (car 3531, BoP M, 3 sessions): 1→2 7900 · 2→3 7350 · 3→4 7400 ·
  4→5 6850 · 5→6 game alert`.
- `LiveState` recebe-os por um `shift_points_for: Callable[[int], dict[int, float | None]]` e o snapshot
  ganha `shift_rpm: float | None` — ponto da mudança atual (ou `rpm_alert_min` como recurso; `None` na
  última mudança/neutro).
- **LEDs:** enchem (verde → amarelo → vermelho) de 70 % do limite até `shift_rpm`; com
  `rpm ≥ shift_rpm` ficam **todos azul fluorescente** (`#00e5ff` com brilho); no limitador continuam a
  piscar a vermelho. O snapshot ganha `shift_now: bool`.

## Erros e casos-limite

| Situação | Comportamento |
|---|---|
| Carro sem sessões | "no shift data for car X — using the game's alert"; LEDs como hoje |
| Mudança sem dados na gama necessária | Essa mudança usa `rpm_alert_min` |
| Ajuste instável / degenerado | `None` → aviso do jogo; nunca exceção |
| `--bop` inválido | Erro do argparse (só H/M/L) |
| Sessão antiga sem `bop` no meta | Lida como `null` |
| Muitas sessões | Só as 20 mais recentes |

## Testes

- `tests/test_shift.py` (frames sintéticos de aceleração a fundo com curva `F(rpm)` e relações conhecidas):
  potência sempre a subir → ponto = limite; curva com pico a meio → ponto antes do limite e próximo do
  cruzamento analítico (±50 rpm); mudanças mais espaçadas → ponto mais tarde; sem dados numa gama →
  `None`; amostras de travagem/curva/troca recente ignoradas; subida corrigida pela inclinação.
- `learn_shift_points`: regra de escolha de sessões (BoP igual > qualquer BoP > nada), limite de 20.
- `tests/test_live_state.py`: `shift_rpm`/`shift_now`; recurso ao `rpm_alert_min`; última mudança sem azul.
- `tests/test_cli.py`: `--bop` gravado no meta; linha dos pontos impressa no arranque.
- Verificação com dados reais (manual, registada no ledger): sessão de 2026-10-27 (car 3531) → 2→3 e
  4→5 dentro de ±150 rpm do teste rápido.

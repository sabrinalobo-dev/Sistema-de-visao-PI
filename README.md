# Sistema-de-visao-PI

Sistema de visão destinado à célula de manufatura do Projeto Integrador da 9ª fase do curso de Engenharia Mecatrônica do IFSC.

O sistema mede uma **flange metálica** com uma webcam **Logitech C270** em duas etapas, **após o torno** e **após a fresadora**. A comunicação com o **CLP do robô** é por **Modbus TCP**. A interface gráfica é feita em **PySide6**, com arquitetura **MVC**.

![IHM](docs/ihm_screenshot.png)

---

## 1. Instalação

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux: source .venv/bin/activate)
pip install -r requirements.txt
python main.py
```

Na primeira execução é criado o arquivo `config/config.json` com os valores padrão. Tudo o que for alterado em **Configurações** e **Calibração** é salvo nele.

---

## 2. Arquitetura MVC

```
main.py                      -> monta Models + View e entrega ao Controller
models/      (sem Qt — Python puro, testável isoladamente)
  config_model.py            -> configuração (JSON), tolerâncias padrão
  flange_inspector.py        -> ALGORITMO DE VISÃO (medidas em pixels)
  measurement_model.py       -> calibração px/mm, conversão, tolerâncias, aprovado/reprovado
  inspection_flow_model.py   -> MÁQUINA DE ESTADOS do fluxo com o robô
  history_model.py           -> registro CSV + imagens
views/       (somente interface: emite sinais e exibe dados)
  main_view.py               -> IHM principal
  settings_dialog.py         -> diálogo de configurações (abas)
  calibration_dialog.py      -> diálogo de calibração
  widgets.py                 -> LED, painel de resultado, tema
controllers/ (liga Models e Views, gerencia hardware em threads)
  main_controller.py         -> orquestra tudo
  camera_thread.py           -> aquisição + análise (QThread)
  camera_discovery.py        -> nomes das câmeras / seleção pelo nome
  modbus_controller.py       -> comunicação com o CLP (QThread)
tools/
  simulador_clp.py           -> simulador de CLP via Modbus TCP real
  gerar_imagens_teste.py     -> imagens sintéticas da flange (OK e NOK)
  diagnostico_camera.py      -> lista câmeras (índice, nome, resolução)
tests/
  test_models.py             -> testes unitários (visão + fluxo)
  integracao_app.py          -> app completa + Modbus servidor/cliente
```

**Regras seguidas:**
- Os **Models** não importam nada de Qt.
- As **Views** não tomam decisões: só emitem sinais (`settings_clicked`, `simulate_signal`...) e têm métodos `set_*`/`show_*`.
- O **Controller** é o único que conhece os dois lados.
- Câmera e Modbus rodam em `QThread`s, então a IHM nunca congela.

---

## 3. O que é medido

| Etapa | Característica | Como |
|---|---|---|
| Torno | Ø externo | contorno externo da silhueta + ajuste de círculo |
| Torno | Ø furo central | contorno interno próximo ao centro |
| Torno | Ø cubo | *caliper radial* (360 raios) + ajuste de círculo |
| Torno | Concentricidade | 2 × distância entre centro do furo e centro externo |
| Fresa | Ø externo / Ø furo central | idem |
| Fresa | Hexágono (entre faces) | *caliper radial* + ajuste de hexágono regular |
| Fresa | Quantidade de furos | contornos internos circulares no anel |
| Fresa | Ø furos (pior caso) | cada furo avaliado individualmente |
| Fresa | Ø primitivo (PCD) | círculo ajustado aos centros dos furos |
| Fresa | Erro de passo angular | maior desvio em relação a 360°/n |

**Detalhes do algoritmo** (`models/flange_inspector.py`):
1. **Silhueta**: filtro Gaussiano, depois limiar de Otsu. A polaridade é detectada automaticamente pela moldura da imagem.
2. **Refinamento sub-pixel**: para cada círculo detectado no binário, a imagem em tons de cinza é amostrada ao longo da normal da borda. O pico do gradiente é localizado com interpolação parabólica. Isso elimina a dependência do limiar: nos testes, o erro caiu de ~0,1 mm para ~0,01 mm.
3. **Cubo/hexágono**: o cubo fica *dentro* da silhueta, então a imagem é desenrolada em coordenadas polares (`cv2.warpPolar`). Em cada ângulo procura-se a borda de maior gradiente entre o furo central e os furos de fixação.
4. **Hexágono regular**: em polar, `r(θ) = a / cos(δ)`, com `δ = ((θ − φ) mod 60°) − 30°`. O sistema procura a rotação φ que torna `r·cos(δ)` constante. A medida entre faces vale `2a`.
5. **Mediana de N quadros** (padrão 7) por inspeção, para reduzir o ruído do sensor.

> ⚠️ Os valores **nominais e tolerâncias padrão são exemplos** (Ø60, furo Ø12, cubo Ø30, hexágono 26, furos Ø5, PCD 46). Ajuste-os ao desenho da peça em **Configurações → Tolerâncias**.

---

## 4. Fluxo de inspeção (máquina de estados)

```
AGUARDANDO_TORNO --(inspecao_torno ↑)--> INSPECIONANDO_TORNO --> RESULTADO_TORNO
                                                                     | (peca_removida ↑)
AGUARDANDO_FRESA <---------------------------------------------------+
      | (inspecao_fresa ↑)
INSPECIONANDO_FRESA --> RESULTADO_FRESA --(peca_removida ↑)--> AGUARDANDO_TORNO
Qualquer estado --(erro/timeout)--> FALHA --(reset)--> AGUARDANDO_TORNO
```

- Os sinais são tratados por **borda de subida**, então manter o sinal em 1 não dispara várias inspeções.
- Um sinal **fora de sequência é ignorado** e registrado no log.
- **Peça reprovada no torno**: por padrão, após a remoção o sistema volta a aguardar uma peça do torno, porque o robô descarta a peça reprovada. Para seguir mesmo assim para a fresa, desmarque a opção em **Configurações → Sistema**.
- **Timeout** (padrão 10 s): se a câmera não responder, o sistema vai para FALHA e liga a saída `erro`.

---

## 5. Modbus TCP — mapa para o programador do CLP

**Modos** (Configurações → Modbus):

| Modo | Quem é quem | Quando usar |
|---|---|---|
| `simulacao` | sem rede | testes na bancada (botões na IHM) |
| `servidor` | **PC = escravo**, CLP = mestre | CLP lê/escreve coils no PC (IP do PC, porta 502) |
| `cliente` | **PC = mestre**, CLP = escravo | PC lê/escreve coils no CLP (informar IP do CLP) |

**Coils** (endereços base 0, todos configuráveis):

| Coil | Direção | Sinal | Significado |
|---|---|---|---|
| 0 | CLP → PC | `inspecao_torno` | robô colocou a peça vinda do torno |
| 1 | CLP → PC | `peca_removida` | robô retirou a peça |
| 2 | CLP → PC | `inspecao_fresa` | robô colocou a peça vinda da fresadora |
| 3 | CLP → PC | `reset_falha` | reset remoto de falha |
| 10 | PC → CLP | `pronto` | aguardando peça |
| 11 | PC → CLP | `ocupado` | inspecionando |
| 12 | PC → CLP | `aprovado` | resultado OK (mantido até `peca_removida`) |
| 13 | PC → CLP | `reprovado` | resultado NOK (mantido até `peca_removida`) |
| 14 | PC → CLP | `concluida` | resultado disponível |
| 15 | PC → CLP | `erro` | falha (câmera, timeout) |
| 16 | PC → CLP | `heartbeat` | alterna a cada 0,5 s (watchdog) |

**Holding registers** (a partir de `registers_base`, padrão 0):

| Reg | Conteúdo |
|---|---|
| 0 | estado (1 aguard. torno, 2 insp. torno, 3 result. torno, 4 aguard. fresa, 5 insp. fresa, 6 result. fresa, 99 falha) |
| 1 | resultado (0 nenhum, 1 aprovado, 2 reprovado) |
| 2 | etapa (1 torno, 2 fresa) |
| 3–6 | contadores: torno OK, torno NOK, fresa OK, fresa NOK |
| 10–18 | medições × 100, na ordem: Ø ext, Ø furo, Ø cubo, concentricidade, hexágono, qtd furos, Ø furos, PCD, erro passo (°) |

**Handshake recomendado no CLP:**
1. Robô posiciona a peça e escreve `inspecao_torno = 1`.
2. CLP aguarda `concluida = 1` e lê `aprovado`/`reprovado`.
3. Robô retira a peça e escreve `peca_removida = 1`.
4. As saídas de resultado desligam e `pronto` volta a 1.
5. Monitore o `heartbeat`. Se ele parar de alternar por mais de 2 s, o PC caiu.

No modo **servidor**, a opção *"zerar a coil de comando após ler"* (padrão ligada) faz o PC devolver a coil a 0 assim que a lê. O CLP só precisa escrever 1, como um pulso. **Se o CLP escrever o sinal continuamente (nível) a cada scan, desligue essa opção.** Caso contrário, cada escrita vira um novo comando.

---

## 6. Como testar SEM o robô

**Nível 1: modo simulação (só o PC)**
1. Gere imagens de teste: `python tools/gerar_imagens_teste.py`. Elas são criadas em `imagens_teste/` com escala de 10 px/mm.
2. Em **Configurações → Câmera → Fonte**, escolha, por exemplo, `imagens_teste/torno_ok.png`.
3. Em **Calibração**, use a imagem `referencia.png` com Ø = 60 mm, ou digite `10` px/mm.
4. Use os botões **Simulação do CLP**: *Peça do torno → Peça removida → Peça da fresa → Peça removida*.
5. Teste reprovações trocando a imagem: `fresa_nok_furo`, `fresa_nok_hexagono`, `fresa_nok_passo`, `fresa_nok_faltando_furo`, `torno_nok_cubo`, `torno_nok_excentrico`.

**Nível 2: Modbus TCP real com o simulador de CLP**
```bash
# Sistema em Modbus = servidor, porta 5020 (portas < 1024 exigem admin no Linux)
python main.py
# Em outro terminal (ou outro PC: troque 127.0.0.1 pelo IP do PC da visão)
python tools/simulador_clp.py --host 127.0.0.1 --porta 5020
```
O simulador tem botões para cada sinal, LEDs das saídas, leitura dos registers e um **ciclo automático** que repete o fluxo completo do robô N vezes.
Para testar o modo `cliente`: `python tools/simulador_clp.py --modo escravo --porta 5020`. Depois configure o sistema com Modbus = cliente, IP 127.0.0.1, porta 5020.

**Nível 3: testes automatizados**
```bash
python -m unittest discover -s tests -v     # visão + máquina de estados
python tests/integracao_app.py             # app completa + Modbus servidor e cliente
```

**Para a operação com o robô**, basta mudar Configurações → Modbus → Modo para `servidor` ou `cliente` e ajustar IP/porta/endereços. Depois volte a Fonte da câmera para `0`.

---

## 7. Seleção da câmera (C270 x webcam do notebook)

O OpenCV identifica as câmeras só por número (0, 1, 2...). A webcam do notebook costuma ser a 0, e o número **muda** quando a C270 troca de porta USB. Por isso o sistema escolhe a câmera pelo **nome**:

- **Configurações → Câmera → "Nome da câmera"** vem com o padrão `C270`. Ao iniciar, o sistema procura uma câmera cujo nome contenha esse texto (ex.: *Logitech HD Webcam C270*) e usa o índice dela.
- O botão **"Procurar câmeras"** lista todas as câmeras conectadas, com índice, nome e resolução. Ao escolher uma, nome e índice são preenchidos.
- **Se a C270 não estiver conectada**, o sistema **não abre outra câmera no lugar**. O status fica vermelho e uma inspeção pedida pelo CLP vai para FALHA (saída `erro`). Isso evita medir com a webcam do notebook.
- Os nomes no Windows vêm da biblioteca `pygrabber` (já incluída no `requirements.txt`). Sem ela, o sistema usa o índice configurado e avisa no log.
- Para conferir no terminal: `python tools/diagnostico_camera.py`.
- Para usar só o índice, deixe "Nome da câmera" vazio.

## 7.1 Montagem da câmera e iluminação (importante para a precisão)

- **Câmera perpendicular** à peça, com suporte rígido. Inclinação causa elipse e erro de medida.
- **Fundo escuro e fosco** (EVA ou feltro preto) e **iluminação difusa por cima** (ring light de LED ou domo). Evite reflexos especulares no metal.
- **Exposição manual** (Configurações → Câmera). A exposição automática varia o brilho e desloca bordas.
- **Foco da C270:** o foco é fixo e fica nítido a partir de ~40 cm. Nessa distância a flange ocupa poucos pixels (~3 px/mm). Para medir bem, a peça deve ocupar a maior parte da imagem, a ~10–15 cm. Para isso é preciso **reajustar o foco da lente**: abrir a carcaça e girar a lente, prática comum em projetos com a C270.
- **Resolução esperada:** com a peça de 60 mm ocupando ~70% da altura (720 px), a escala fica em ~8–10 px/mm (0,1 mm/px). O refinamento sub-pixel melhora a repetibilidade, mas **distorção da lente, perspectiva e qualidade da borda** limitam a exatidão real a algo como ±0,05–0,1 mm. Para tolerâncias apertadas (±0,05 mm), avalie com um estudo de repetibilidade (MSA/GR&R) e considere uma lente telecêntrica ou uma câmera industrial.
- **Calibração:** use uma peça-padrão medida com micrômetro, posicionada no mesmo plano (altura) das peças. Refaça a calibração sempre que a câmera for movida.

---

## 8. Resultados e rastreabilidade

- `resultados/inspecoes_AAAAMMDD.csv` registra data/hora, origem (automático/manual), etapa, resultado e todas as medições. É separado por `;`, para abrir direto no Excel.
- `resultados/imagens/AAAAMMDD/*.jpg` guarda a imagem de cada inspeção com as medições desenhadas.

## 9. Botões da IHM

| Botão | Função |
|---|---|
| ▶ Inspeção manual | inspeciona a etapa selecionada **sem** enviar nada ao CLP (ajuste/setup) |
| Salvar imagem | salva o quadro atual (útil para ajustar iluminação) |
| Calibração | calcula px/mm com uma peça-padrão |
| ⚙ Configurações | câmera, processamento, Modbus, tolerâncias, sistema (senha padrão: `1234`) |
| Reset falha | sai do estado FALHA e volta a aguardar peça do torno |

**Simulação guiada:** só o botão do **próximo sinal esperado** fica habilitado e destacado em amarelo. A barra de status no rodapé mostra o que o sistema espera e explica quando um sinal do CLP é ignorado por estar fora de ordem.

**Sem calibração:** a inspeção manual é bloqueada com um aviso. Uma inspeção pedida pelo CLP vai para **FALHA** (saída `erro`) em vez de REPROVADO, para não refugar peças boas por erro de configuração.

## 10. Solução de problemas

| Sintoma | Verificar |
|---|---|
| Abre a webcam do notebook | preencha "Nome da câmera" = `C270` (ou use "Procurar câmeras"); confirme que o `pygrabber` está instalado |
| "'C270' não encontrada" | C270 desconectada ou com outro nome: veja `python tools/diagnostico_camera.py` |
| "Câmera N não encontrada" | `python tools/diagnostico_camera.py`; testar backend `dshow`/`msmf` |
| "Peça fora do campo de visão" | peça encostando na borda da imagem: afaste a câmera |
| Furos não detectados | aumente o contraste/iluminação; reduza "área mínima de furo" |
| Cubo/hexágono sem medida | contraste insuficiente entre a face do cubo e a flange: ajuste a luz ou reduza "gradiente mínimo" |
| Modbus "não foi possível abrir 0.0.0.0:502" | porta em uso ou sem permissão; libere no firewall do Windows |
| Botão de simulação desabilitado | o sistema espera outro sinal: veja a barra de status / passo destacado no fluxo |
| Inspeções repetidas no modo servidor | o CLP escreve em nível: desative "zerar a coil de comando" |

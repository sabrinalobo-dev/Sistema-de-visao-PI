# Software AOI PI manufatura v1.0.0

**Versão 1.0.0**: inspeção óptica automática (AOI) da flange, do repositório Sistema-de-visao-PI.

Sistema de visão destinado à célula de manufatura do Projeto Integrador da 9ª fase do curso de Engenharia Mecatrônica do IFSC.

O sistema mede uma **flange metálica** com uma webcam **Logitech C270** em duas etapas:
- **após o torno**, pela **vista lateral**: a silhueta forma 2 retângulos, a flange e o cubo;
- **após a fresadora**, pela **vista superior**: **somente os furos** (furo central e os 6 furos de fixação). A comunicação com o **CLP do robô** é por **Modbus TCP**. A interface gráfica é feita em **PySide6**, com arquitetura **MVC**.

| Após o torno (vista lateral) | Após a fresadora (vista superior) |
|---|---|
| ![IHM torno](docs/ihm_torno.png) | ![IHM fresa](docs/ihm_screenshot.png) |

---

## Download e instalação (sem VS Code e sem Python)

Para só **usar** o sistema na célula, não é preciso VS Code, Python nem o código: basta o arquivo `SistemaVisao.exe`.

**Baixar**
1. Abra a página de versões: **https://github.com/sabrinalobo-dev/Sistema-de-visao-PI/releases/latest**
2. Em **Assets**, clique em **`SistemaVisao.exe`** para baixar (~105 MB).
   - O navegador pode avisar que o arquivo "não é baixado com frequência". Clique em **⋯ → Manter → Mostrar mais → Manter mesmo assim**.

**Instalar**
1. Crie uma pasta só para o sistema, por exemplo `C:\SistemaVisao`.
2. Mova o `SistemaVisao.exe` da pasta Downloads para ela. Não deixe o arquivo solto na área de trabalho: ele cria pastas ao lado de si.
3. Dê dois cliques no `SistemaVisao.exe`.
   - Se aparecer **"O Windows protegeu o computador"** (SmartScreen), clique em **Mais informações → Executar assim mesmo**. O aviso aparece porque o programa não tem assinatura digital.
   - Se o **Controle Inteligente de Aplicativos** bloquear sem dar opção, o programa não abre nesse computador enquanto esse recurso estiver ligado (Segurança do Windows → Controle de aplicativos e do navegador).
4. Na primeira execução (leva alguns segundos), ele cria ao lado do `.exe`:
   - `config/`: configuração, calibração, tolerâncias e holding registers;
   - `docs/`: tabuleiros para imprimir, mapa do Modbus e este README;
   - `resultados/`: CSV e imagens das inspeções (Aprovada / Reprovada).
5. Para ter um atalho: clique com o botão direito no `.exe` → **Mostrar mais opções → Enviar para → Área de trabalho (criar atalho)**.

**Primeiro uso**
- Se o Windows perguntar sobre o **firewall**, clique em **Permitir**, senão o CLP não conecta (modo servidor, porta Modbus).
- Em **Configurações → Câmera** (senha padrão `1234`), confira se a C270 foi encontrada.
- Se a câmera, a posição ou a luz forem diferentes das usadas aqui, refaça a **Calibração** (fundo, planificação e escala).

**Atualizar para uma versão nova**: baixe o novo `SistemaVisao.exe` e substitua o antigo na mesma pasta. A pasta `config/` existente é mantida, com a calibração daquele computador.

Também dá para levar o arquivo num **pendrive**: copie o `.exe` do pendrive para a pasta `C:\SistemaVisao` e siga a partir do passo 3.

---

## 1. Instalação

Há três formas de rodar o sistema:

| Forma | Precisa de Python? | Quando usar |
|---|---|---|
| **Executável** (`SistemaVisao.exe`) | não | computador da célula, sem instalar nada (ver *Download e instalação*) |
| **Atalho** `Iniciar Sistema de Visao.bat` | sim | abrir com dois cliques no PC de desenvolvimento |
| `python main.py` | sim | desenvolvimento e testes |

Pelo código-fonte:

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux: source .venv/bin/activate)
pip install -r requirements.txt
python main.py
```

Na primeira execução é criado o arquivo `config/config.json` com os valores padrão. Tudo o que for alterado em **Configurações** e **Calibração** é salvo nele.

### 1.1 Executável para outro computador

```bash
pip install pyinstaller
python tools/gerar_executavel.py
```

O resultado é **um único arquivo**, `dist/SistemaVisao.exe` (~105 MB, fora do Git). Ele leva dentro o Python, as bibliotecas, a configuração atual (calibração, tolerâncias, fundos) e os documentos.

- Copie **só esse arquivo** para o outro computador, numa pasta própria (ex.: `C:\SistemaVisao\`). Não precisa de Python.
- Na primeira execução, ele cria ao lado de si as pastas `config/` (configuração editável), `docs/` (tabuleiros, mapa do Modbus e README) e `resultados/`.
- Ele leva alguns segundos a mais para abrir, porque se descompacta a cada execução. Para abrir mais rápido, use `python tools/gerar_executavel.py --pasta`, que gera a pasta `dist/SistemaVisao/` (copie a pasta inteira).
- Na primeira execução em modo servidor, **permita o programa no firewall** (porta Modbus).
- Confira a câmera em Configurações → Câmera e **refaça a calibração** se a montagem for diferente.
- O `.exe` não é assinado. Com o **Controle Inteligente de Aplicativos** do Windows ligado, ele pode ser bloqueado.
- Para atualizar, substitua só o `.exe`: a pasta `config/` que já existe ao lado dele é mantida, com a calibração daquele computador.

**Publicar o `.exe` para download** (quem mantém o repositório): o arquivo passa de 100 MB e não pode ir no Git. Ele é publicado como **Release** do GitHub:
1. Gere o `.exe` com `python tools/gerar_executavel.py`.
2. No GitHub, abra **Releases → Draft a new release**.
3. Em **Choose a tag**, digite a versão (ex.: `v1.0.0`) e clique em **Create new tag**. Título: `Software AOI PI manufatura v1.0.0`.
4. Arraste `dist/SistemaVisao.exe` para a área **Attach binaries** e espere o envio terminar.
5. Clique em **Publish release**. O link `…/releases/latest` passa a apontar para ela.

---

## 2. Arquitetura MVC

```
main.py                      -> monta Models + View e entrega ao Controller
models/      (sem Qt — Python puro, testável isoladamente)
  config_model.py            -> configuração (JSON), tolerâncias padrão
  flange_inspector.py        -> VISÃO vista SUPERIOR (medidas em pixels)
  side_inspector.py          -> VISÃO vista LATERAL: 2 retângulos (pixels)
  measurement_model.py       -> calibração px/mm POR ETAPA, conversão, tolerâncias
  rectifier.py               -> planificação com tabuleiro xadrez (lente + perspectiva)
  inspection_flow_model.py   -> MÁQUINA DE ESTADOS do fluxo com o robô
  history_model.py           -> registro CSV + imagens
  stabilizer.py              -> estabiliza os números do vídeo ao vivo
  image_io.py                -> lê/grava imagens (aceita caminhos com acentos)
views/       (somente interface: emite sinais e exibe dados)
  main_view.py               -> IHM principal
  settings_dialog.py         -> diálogo de configurações (abas)
  calibration_dialog.py      -> diálogo de calibração (abas: fundo, planificação, escala, erro)
  part_diagram.py            -> desenho da peça com as cotas (aba Tolerâncias)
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
  gerar_tabuleiro.py         -> tabuleiro xadrez em PNG para imprimir (A4/A3)
  gerar_mapa_registradores.py-> imagem do mapa de holding registers (docs/)
  gerar_executavel.py        -> gera o executável com PyInstaller (dist/)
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

### Etapa 1: após o torno (VISTA LATERAL, "2 retângulos")

```
        ┌──────┐            <- cubo   (estreito e alto)
        │      │
  ┌─────┴──────┴─────┐      <- ombro
  │                  │      <- flange (largo e baixo)
  └──────────────────┘
```

| Característica | Como |
|---|---|
| Largura da flange (= Ø externo) | mediana das larguras sub-pixel das linhas da flange |
| Altura (espessura) da flange | face livre da flange até o ombro, medida nas colunas só de flange |
| Largura do cubo (= Ø do cubo) | mediana das larguras sub-pixel das linhas do cubo |
| Altura do cubo | ombro até o topo do cubo |
| Altura total | face da flange até o topo do cubo |
| Desalinhamento do cubo | distância horizontal entre o centro do cubo e o centro da flange |

**Algoritmo** (`models/side_inspector.py`):
1. **Silhueta por diferença do fundo**: cada pixel é comparado com a cor que o **fundo** teria naquele ponto.
   - **Com fundo capturado** (botão *Capturar fundo* na Calibração, sem a peça): compara com o mesmo pixel do fundo vazio. Resolve gradientes de luz, manchas e textura. **Recomendado com luz de frente.**
   - **Sem fundo capturado**: o fundo é modelado como um **gradiente suave**, um polinômio de 2º grau ajustado à moldura da imagem.
   - É peça o que tem **tom de cor diferente**, é **bem mais claro** ou é muito diferente na cor. O que é só **mais escuro com o mesmo tom** é **sombra** e não conta. Com luz de fundo, essa supressão de sombra é desligada automaticamente.
   - É escolhido o maior objeto que **não toca a borda**.
2. **Orientação automática**: a peça pode estar **em pé, deitada ou girada em qualquer ângulo**. O retângulo mínimo da silhueta dá o eixo aproximado. As duas orientações possíveis são testadas, e vale aquela em que a parte estreita fica de um lado só da parte larga. Depois vem o ajuste fino do ângulo, degrau por degrau.
3. **Separação dos retângulos**: as linhas com largura ≥ 90% da maior pertencem à flange. O cubo é **o degrau vizinho, de largura constante**. Se a peça tiver mais degraus, os outros entram só na **altura total** (comprimento total da peça).
4. **Refinamento sub-pixel**: pico do gradiente com interpolação parabólica. As larguras vêm da mediana por linha. Para as alturas, cada borda (face livre, ombro, fim do degrau, ponta) é encontrada **coluna a coluna, caminhando de dentro da peça até a silhueta acabar**. Isso funciona com degrau seco, **chanfrado ou levemente curvo (perspectiva)** e com **ponta arredondada**. A medida é feita entre **retas ajustadas** a essas bordas, no eixo da peça.
   - O ângulo fino usa as bordas sub-pixel da silhueta, com rejeição de pontos espúrios e 2 iterações.
   - A rotação é feita num recorte com folga, então a peça nunca é cortada ao girar.
5. **Verificação de qualidade**: a medida é **RECUSADA** quando a largura de um degrau varia mais que 3% ("Silhueta irregular — verifique iluminação/fundo") ou quando aparecem degraus significativos **dos dois lados** do diâmetro maior. Um chanfro ou arredondamento curto na ponta é tolerado. Sombra, reflexo ou peça confundida com o fundo **nunca geram um número errado com confiança**.
6. **Regressão com a peça real**: a silhueta da peça de teste do laboratório está em `tests/dados/silhueta_peca_laboratorio.png`. O teste confere se ela é medida e se a medida é coerente em duas escalas.

Testes (imagens sintéticas com ruído): erro ≤ 0,02 mm a 0°, 32°, 90°, 147° e −60°, com 2 ou 3 degraus.

### Etapa 2: após a fresadora (VISTA SUPERIOR)

Após a fresa **só os furos são inspecionados** (o cubo é cilíndrico; contorno externo e cubo servem apenas de referência):

| Característica | Como |
|---|---|
| Ø furo central | contornos + ajuste de círculo + refinamento sub-pixel |
| Quantidade de furos | contornos internos circulares no anel (nominal 6) |
| Ø furos (pior caso) | cada um dos furos avaliado individualmente |

**Algoritmo** (`models/flange_inspector.py`):
1. **Silhueta** (Otsu): o contorno externo dá o Ø externo, e os contornos internos dão o furo central e os furos de fixação.
2. **Refinamento sub-pixel**: para cada círculo, a imagem é amostrada ao longo da normal da borda, e o pico do gradiente é localizado com interpolação parabólica. Isso elimina a dependência do limiar.

Nas duas vistas, cada inspeção usa a **mediana de N quadros** (padrão 15).

### Critério de aprovação: semelhança mínima (padrão 80%)

Em **Configurações → Tolerâncias → "Aprovação por semelhança com o valor nominal"** (ligado por padrão):

`semelhança = 100% − |medido − nominal| / nominal × 100%`

A medida é aprovada se a semelhança for **≥ 80%**, ou seja, se ficar até 20% do valor nominal. Exemplo: Ø nominal 30 mm aceita de 24,00 a 36,00 mm. Uma medida de 31,01 mm tem 96,6% de semelhança. A tabela de medições mostra a coluna **"Semelh."**.

- Valem só para medidas com **nominal > 0**. **Desalinhamento** (nominal zero) e **quantidade de furos** usam sempre a tolerância em mm/unidades da tabela.
- Com a opção **desligada**, vale a tolerância em mm de cada cota (Nominal + Tol. inferior / superior).
- ⚠️ ±20% é uma faixa **muito larga** para metrologia: serve para testes de bancada. Na inspeção valendo, use a tolerância do desenho.

> ⚠️ Os valores **nominais e tolerâncias padrão são exemplos**:
> - lateral: flange 60 × 8, cubo 30 × 10, altura total 18;
> - topo: furo central Ø12, 6 furos Ø5.
> Ajuste-os ao desenho da peça em **Configurações → Tolerâncias**. Cada etapa mostra um **desenho da peça** com letras (A, B, C…) indicando onde fica cada tolerância da tabela.

### Usar ou não a tolerância para aprovar/reprovar

Em **Configurações → Tolerâncias**, cada etapa (torno / fresa) tem a opção **"Usar as tolerâncias para APROVAR / REPROVAR a peça nesta etapa"**:

- **marcada** (padrão): a peça é aprovada ou reprovada pelas tolerâncias da tabela;
- **desmarcada**: a peça é apenas **medida** — o resultado é sempre **APROVADO** quando a peça é detectada, e a tabela de medições mostra "medido" em vez de OK/NOK. Peça não detectada ou etapa não calibrada continuam sendo **reprovadas**.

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
| `servidor` | **PC = escravo**, CLP = mestre | CLP lê/escreve os registradores no PC (IP do PC, porta 502) |
| `cliente` | **PC = mestre**, CLP = escravo | PC lê/escreve os registradores no CLP (informar IP do CLP) |

**Endereços:** cada informação tem o **seu** holding register (endereço base 0), escolhido em **Configurações → Holding registers**. A aba tem uma tabela com **Enviar | Informação | Direção | Holding register | Valores**, o botão "Numerar em sequência a partir de…" e um aviso que impede salvar dois itens no mesmo endereço. Desmarque "Enviar" para não escrever uma informação. Os endereços abaixo são os **padrões**. Endereços em sequência são enviados numa única escrita.

![Mapa de holding registers](docs/mapa_holding_registers.png)

A imagem acima é gerada a partir do `config/config.json` atual com `python tools/gerar_mapa_registradores.py`.

**Operação e status:**

| Reg | Direção | Nome | Valores |
|---|---|---|---|
| 100 | CLP → PC | Comando | **0** nenhum · **1** peça do torno (`inspecao_torno`) · **2** peça da fresa (`inspecao_fresa`) · **3** peça removida (`peca_removida`) · **4** reset de falha (`reset_falha`) |
| 101 | PC → CLP | Status | **1** aguardando peça · **2** ocupado (inspecionando) · **3** aprovado · **4** reprovado · **5** falha |

Aprovado/reprovado ficam no status até o comando `3` (peça removida). Depois o status volta a `1`. Um comando fora de sequência (ex.: `2` quando o sistema espera a peça do torno) é ignorado e registrado no log da IHM.

**Dados da inspeção** (PC → CLP, somente leitura para o CLP):

| Reg | Informação | Valores |
|---|---|---|
| 0 | estado do fluxo | 1 aguard. torno · 2 insp. torno · 3 result. torno · 4 aguard. fresa · 5 insp. fresa · 6 result. fresa · 99 falha |
| 1 | resultado da última inspeção | 0 nenhum · 1 aprovado · 2 reprovado |
| 2 | etapa | 0 nenhuma · 1 torno · 2 fresa |
| 3–6 | contadores (ciclo automático; zeram ao reiniciar o programa) | torno OK · torno NOK · fresa OK · fresa NOK |
| 10–15 | **valor** das medidas do torno, mm × 100 | 10 largura flange · 11 altura flange · 12 largura cubo · 13 altura cubo · 14 altura total · 15 desalinhamento |
| 16–18 | **valor** das medidas da fresa | 16 Ø furo central (mm × 100) · 17 quantidade de furos (inteiro, ex.: 6) · 18 Ø furos, pior furo (mm × 100) |
| 20–25 | **situação** das medidas do torno (mesma ordem de 10–15) | 0 não inspecionada · 1 aprovada · 2 reprovada |
| 26–28 | **situação** das medidas da fresa (mesma ordem de 16–18) | 0 não inspecionada · 1 aprovada · 2 reprovada |

- Valores e situações guardam a **última inspeção de cada etapa**: depois da fresa, os registradores do torno continuam com a peça do torno. O reset do fluxo zera tudo.
- "Não inspecionada" (situação 0) = medida desmarcada como **Ativo** em Tolerâncias, ou etapa com "Usar as tolerâncias para aprovar/reprovar" desligado. O **valor** é enviado mesmo assim.
- Medida não feita (ex.: peça não encontrada): valor 0.
- Maior valor possível: 65535 (655,35 mm). Negativos viram 0.

**Handshake recomendado no CLP:**
1. Aguarde `status = 1` (aguardando).
2. Robô posiciona a peça e escreve `comando = 1` (torno) ou `comando = 2` (fresa).
3. O PC executa o comando e devolve `comando = 0`, que é a confirmação de recebimento. O status passa a `2` (ocupado).
4. Aguarde `status = 3` (aprovado) ou `status = 4` (reprovado).
5. Robô retira a peça e escreve `comando = 3`. O status volta a `1`.
6. `status = 5` indica falha (etapa não calibrada, câmera sem resposta, timeout). Depois de corrigir a causa, faça o reset pelo botão **"Reset falha"** da IHM ou escreva `comando = 4` pelo CLP. O fluxo volta a "aguardando peça do torno" e o status volta a `1`.

O comando `4` é aceito em qualquer estado, não só em falha. Fora de falha, ele aborta o ciclo em andamento e reinicia no torno. Use-o também para ressincronizar o CLP com o sistema de visão.

A opção *"zerar o registrador de comando após ler"* (padrão ligada) vale nos modos servidor e cliente. Com ela, o CLP só precisa escrever o código uma vez. **Se o CLP reescrever o código a cada scan, desligue essa opção e faça o próprio CLP voltar o comando a 0** quando o status mudar. Caso contrário, cada escrita vira um novo comando.

---

## 6. Como testar SEM o robô

**Nível 1: modo simulação (só o PC)**
1. Gere imagens de teste: `python tools/gerar_imagens_teste.py`. Elas são criadas em `imagens_teste/` com escala de 10 px/mm.
2. Em **Configurações → Câmera → Fonte**, escolha, por exemplo, `imagens_teste/torno_ok.png`.
3. Em **Configurações → Câmera**, escolha a imagem do torno (lateral) em "Índice ou arquivo" e a da fresa (superior) em "Fresa — índice ou arquivo". O sistema troca de imagem sozinho a cada etapa.
4. Em **Calibração**, calibre as **duas etapas** com referência 60 mm: a etapa torno com `referencia_lateral.png` e a etapa fresa com `referencia_superior.png`. Ou digite `10` px/mm em cada uma.
5. Use os botões **Simulação do CLP**, seguindo o botão amarelo: *Peça do torno → Peça removida → Peça da fresa → Peça removida*.
6. Teste reprovações trocando as imagens:
   - **luz de frente + fundo capturado**: use `fundo_vazio_luz_frente.png` como câmera e clique em *Capturar fundo*. Depois troque para `torno_luz_frente.png`.
   - **lateral**: `torno_nok_cubo`, `torno_nok_espessura`, `torno_nok_altura_cubo`, `torno_nok_desalinhado`. Para casos que devem aprovar: `torno_ok_inclinada`, `torno_ok_invertida`. Há também `torno_3degraus_girada`, uma peça de 3 degraus deitada e girada, como a peça de teste do laboratório.
   - **superior**: `fresa_nok_furo`, `fresa_nok_furo_central`, `fresa_nok_faltando_furo` (e `fresa_nok_passo`, `fresa_nok_excentrico`, que agora são aprovadas — após a fresa só os furos são inspecionados).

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

## 7.1 Uma ou duas câmeras

- **Uma câmera**: o robô apresenta a peça de lado (torno) e depois de cima (fresa). Deixe os campos "Fresa — ..." **vazios** em Configurações → Câmera.
- **Duas câmeras**: uma lateral (torno) e uma superior (fresa). Preencha "Fresa — nome da câmera" ou "Fresa — índice". O sistema **troca de câmera automaticamente** quando o fluxo passa para a fresa e volta ao terminar o ciclo.
- Em ambos os casos, **calibre as duas etapas**: as escalas são diferentes porque as distâncias até a câmera são diferentes.

## 7.2 Montagem da câmera e iluminação (importante para a precisão)

**Vista lateral (torno)**: a iluminação é o fator mais importante. Use o botão **"Ver máscara"** na tela principal. Ele pinta de verde o que o sistema enxerga como peça, e o verde deve cobrir **a peça inteira e só a peça**.

> ⚠️ **Lição da peça de teste (iluminação de frente + fundo de papelão)**: a metade de baixo do cilindro ficou **da mesma cor do fundo**, e a **sombra** embaixo da peça ficou escura. A borda inferior real "some" na imagem, e o sistema recusa a medida. Não é um problema de software: **a borda não está na imagem**.

**Com luz de frente, capture o fundo:**
1. Abra *Calibração*, escolha a etapa e **retire a peça**.
2. Clique em **"Capturar fundo (SEM a peça)"**.
3. Coloque a peça e confira com **"Ver máscara"**.

Recapture sempre que mudar a luz, o fundo ou a posição da câmera. Nos testes com fundo claro/escuro e sombra, sem o fundo capturado a peça não era separada do fundo. Com o fundo capturado, a silhueta sai inteira e a sombra é ignorada, com erro de ~0,1 mm a 6 px/mm.

Montagens que funcionam, da melhor para a mais simples:
1. **Luz de fundo (backlight)**: um painel de LED difuso (ou tablet/celular com tela branca + folha de papel vegetal) **atrás da peça**. A silhueta sai escura e perfeita, sem sombra. É a montagem mais precisa.
2. **Fundo preto fosco** (EVA ou feltro preto) + luz difusa de frente/de cima. A peça metálica contrasta com o preto, e a sombra some no preto.
3. **Fundo branco fosco** + luz difusa sem sombra (duas luzes, uma de cada lado).

Também:
- A câmera deve ficar **na altura do meio da peça**, olhando reto (eixo óptico horizontal). Câmera acima ou abaixo faz aparecer a face de cima ou de baixo e cria perspectiva.
- A peça deve apoiar sobre a **face livre da flange** (ou ser segurada pelo robô) sempre na mesma distância da câmera.

**Vista superior (fresa)**:

- **Câmera perpendicular** à peça, com suporte rígido. Inclinação causa elipse e erro de medida.
- **Fundo escuro e fosco** (EVA ou feltro preto) e **iluminação difusa por cima** (ring light de LED ou domo). Evite reflexos especulares no metal.
- **Exposição manual** (Configurações → Câmera). A exposição automática varia o brilho e desloca bordas.
- **Foco da C270:** o foco é fixo e fica nítido a partir de ~40 cm. Nessa distância a flange ocupa poucos pixels (~3 px/mm). Para medir bem, a peça deve ocupar a maior parte da imagem, a ~10–15 cm. Para isso é preciso **reajustar o foco da lente**: abrir a carcaça e girar a lente, prática comum em projetos com a C270.
- **Resolução esperada:** com a peça de 60 mm ocupando ~70% da altura (720 px), a escala fica em ~8–10 px/mm (0,1 mm/px). O refinamento sub-pixel melhora a repetibilidade, mas **distorção da lente, perspectiva e qualidade da borda** limitam a exatidão real a algo como ±0,05–0,1 mm. Para tolerâncias apertadas (±0,05 mm), avalie com um estudo de repetibilidade (MSA/GR&R) e considere uma lente telecêntrica ou uma câmera industrial.
- **Calibração (por etapa):** use uma peça-padrão medida com micrômetro, posicionada exatamente onde ficam as peças. Na **lateral**, a referência é a **largura** do retângulo maior (Ø externo da peça-padrão vista de lado). No **topo**, é o **Ø externo**. Refaça a calibração da etapa sempre que a câmera dela for movida.

---

**Perspectiva**: se a câmera não estiver **perpendicular** ao eixo da peça, a ponta mais próxima aparece maior e os degraus parecem "chanfrados", porque se vê a face do cilindro. O sistema tolera esse efeito, mas ele **erra a medida**. Alinhe a câmera de frente para a peça, na altura do eixo, e o mais longe possível com a peça ainda grande na imagem.

**Escala**: a peça deve ocupar boa parte da imagem. Com a peça ocupando ~300 px (≈4,5 px/mm), cada pixel vale ~0,2 mm. Aproxime a câmera (e reajuste o foco da C270) para chegar a 10 px/mm ou mais.

## 7.3 Unidades: tudo em mm

Todas as medidas da IHM, da imagem, do CSV e dos registers Modbus estão em **mm**. A quantidade de furos é a única exceção (número inteiro).
- **Sem calibração** não há como converter para mm. As cotas aparecem como `--- mm` e uma faixa vermelha "ETAPA NÃO CALIBRADA" aparece na imagem.
- Ao abrir o programa, um aviso lista as etapas que faltam calibrar.
- No diálogo de **Calibração**, a referência já vem preenchida com a **medida nominal** da peça: largura da flange na etapa torno, Ø externo na etapa fresa. Com uma peça-padrão conferida no paquímetro/micrômetro, basta clicar em *Medir referência* e depois em *Aplicar nesta etapa*.

## 7.4 Números estáveis (sem "dançar")

- **Vídeo ao vivo:** o valor mostrado é a **mediana dos últimos 15 quadros**, com uma **zona morta de 0,02 mm**: o número só muda se a medida variar mais que isso. A trava é individual por medida. Se a peça for trocada ou sair da imagem, o valor é atualizado na hora. Os dois parâmetros ficam em Configurações → Processamento.
- **Inspeção (resultado enviado ao CLP):** usa a mediana de **15 quadros**.
- **Ataque à causa:** em Configurações → Câmera → **"Ajustes do driver da câmera"**, desligue a **exposição automática**, ajuste o **anti-flicker para 60 Hz** e desligue o **balanço de branco automático**. Esse botão depende do backend `dshow` no Windows.

## 7.5 Planificação automática da imagem (vista superior)

A câmera nunca fica perfeitamente perpendicular à mesa. Com ela inclinada, o lado mais distante encolhe: a borda externa da flange, que é um **círculo**, aparece como **elipse**, e os furos ficam com medidas diferentes em X e em Y.

Na etapa da fresa, o sistema **planifica a imagem sozinho**, sem nenhum acessório:

1. ajusta uma elipse ao contorno externo da peça;
2. estica a imagem na direção do eixo menor até a elipse virar círculo, e a imagem fica como se a câmera estivesse reta;
3. mede o furo central e os furos **em pixels nessa imagem planificada** e converte para mm com a escala da calibração.

O vídeo ao vivo e as imagens salvas mostram a imagem já planificada, com a inclinação compensada escrita no rodapé. A calibração ("Medir referência") também mede a peça-padrão planificada, então a escala fica coerente com as medidas. A planificação pode ser desligada em `processing.auto_planify` no `config.json`.

A correção vale para inclinações pequenas, de até ~35°. Ela não corrige a distorção da lente. Por isso, mantenha a peça perto do centro da imagem.

## 7.6 Planificação com tabuleiro xadrez (Calibração)

Para corrigir **também a distorção da lente** e a perspectiva em **qualquer etapa** (torno ou fresa), use um **tabuleiro xadrez** impresso, colado numa placa plana. Já há dois prontos para imprimir em A4, em `docs/`: `tabuleiro_A4_10x7_casa25mm.png` (padrão) e `tabuleiro_A4_7x5_casa35mm.png` (casas maiores, para câmera mais longe). Imprima em **100% / tamanho real** e confira com régua a barra de 100 mm do rodapé. Para outros tamanhos: `python tools/gerar_tabuleiro.py --casas-h 7 --casas-v 5 --casa-mm 35 [--papel A3]`. Fica em **Calibração → aba 2. Planificação**:

1. escolha a etapa e coloque o tabuleiro **no plano de medição** (onde fica a peça), inteiro na imagem, plano e sem reflexo;
2. informe o número de **casas** na horizontal e na vertical e o tamanho de **uma casa** em mm (meça com paquímetro);
3. clique em **"Calcular planificação (tabuleiro)"**. O sistema encontra os cantos, calcula a distorção radial da lente (k1, k2) e a homografia do plano, e passa a planificar **todos os quadros da etapa** (vídeo ao vivo, inspeções, calibração e o fundo de referência);
4. **refaça a escala** (aba 3. Escala): meça a peça-padrão e aplique. Se a peça ficar **na mesma altura** do tabuleiro, dá para usar **"Usar escala do tabuleiro"**.

"Remover planificação" volta à imagem original da câmera. A planificação fica salva em `config.json` (`calibration.<etapa>.rectify`). Código: `models/rectifier.py`.

### Erro de medição

A aba **Erro de medição** da Calibração mostra:

- **Planificação**: depois de planificar, cada canto do tabuleiro é comparado com a grade ideal: **erro médio e máximo em mm**, o maior erro no **tamanho de uma casa** e o RMS do ajuste da lente (px);
- **Peça-padrão**: ao clicar em **"Medir referência"**, a referência é medida com a **escala atual** e comparada com a medida real: **medido, erro em mm e em %** (verde até 0,5%, vermelho acima), mais a **repetibilidade** (desvio-padrão entre os quadros). Depois de aplicar uma nova escala, meça de novo para confirmar que o erro ficou perto de zero. O último resultado fica salvo em `calibration.<etapa>.check`.

Calcular ou remover a planificação apaga o erro da peça-padrão salvo, porque a geometria da imagem mudou.

## 8. Resultados e rastreabilidade

- `resultados/inspecoes_AAAAMMDD.csv` registra data/hora, origem (automático/manual), etapa, resultado e todas as medições. É separado por `;`, para abrir direto no Excel.
- A imagem de cada inspeção, com as medições desenhadas, é separada por resultado e etapa:
  ```
  resultados/
    Aprovada/
      Aprovada torno/    0001_aprovada_09-12-2026_17-50-04.png
      Aprovada fresa/
    Reprovada/
      Reprovada torno/   0001_reprovada_09-12-2026_17-52-10.png
      Reprovada fresa/
  ```
  Nome: `número_aprovada|reprovada_DD-MM-AAAA_HH-MM-SS.png`. A data e a hora da captura também ficam escritas no canto superior direito da imagem. O número é sequencial em cada pasta e continua de onde parou depois de reiniciar o programa. As 4 pastas são criadas ao abrir o programa.

## 9. Botões da IHM

| Botão | Função |
|---|---|
| Ver máscara | pinta de verde o que o sistema enxerga como peça, para ajustar luz e fundo |
| ▶ Inspeção manual | inspeciona a etapa selecionada **sem** enviar nada ao CLP (ajuste/setup) |
| Salvar imagem | salva o quadro atual em `resultados/imagens/AAAAMMDD/`: a imagem **original** (PNG, sem perda) e a imagem **com as medições** (JPG, com a data/hora escrita na imagem). Nome com data e hora: `original_09-12-2026_17-50-04.png`, `medicoes_09-12-2026_17-50-04.jpg`. Mostra uma confirmação com o caminho. |
| Calibração | por etapa, em abas: **1. Fundo**, **2. Planificação** (tabuleiro xadrez), **3. Escala** (px/mm com peça-padrão) e **Erro de medição** |
| ⚙ Configurações | câmera, processamento, Modbus, **holding registers**, tolerâncias, sistema (senha padrão: `1234`) |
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
| Peça não detectada com luz de frente / fundo com gradiente | **Capture o fundo**: Calibração → retire a peça → *Capturar fundo (SEM a peça)* |
| "Silhueta irregular — verifique iluminação/fundo" | ligue **Ver máscara**: o verde deve cobrir a peça inteira e só ela. Corrija luz/fundo (ver 7.2) |
| "Não foi possível separar os 2 retângulos" | vista lateral: cubo e flange com larguras muito parecidas (<10%) ou silhueta incompleta; verifique a luz de fundo |
| Medidas laterais instáveis | câmera fora da altura do meio da peça (perspectiva) ou peça em distância variável |
| Cubo sem medida (vista superior) | contraste insuficiente entre a face do cubo e a flange: ajuste a luz ou reduza "gradiente mínimo" |
| Modbus "não foi possível abrir 0.0.0.0:502" | porta em uso ou sem permissão; libere no firewall do Windows |
| Botão de simulação desabilitado | o sistema espera outro sinal: veja a barra de status / passo destacado no fluxo |
| "Salvar imagem" não gravava | caminho com acentos (ex.: `Graduação`): o `cv2.imwrite` falha em silêncio no Windows. **Corrigido**: o sistema grava via `models/image_io.py` e confirma o caminho. |
| Imagem de teste não abre como câmera | mesmo problema de acentos no `cv2.imread`, também **corrigido**. Vídeos (.mp4/.avi) em pasta com acento ainda podem falhar: prefira imagens ou copie o vídeo para uma pasta sem acento. |
| Inspeções repetidas no modo servidor | o CLP escreve em nível: desative "zerar o registrador de comando" |

---

## 11. Histórico de versões

### v1.0.0: Software AOI PI manufatura

- **Fresa**: inspeciona só os furos (furo central, quantidade e Ø dos 6 furos). O cubo é tratado como círculo (o hexágono foi removido).
- **Tolerâncias**: desenho da peça do torno e da fresa com a letra de cada cota, e opção por etapa para usar ou não as tolerâncias para aprovar/reprovar ("somente medição").
- **Imagens de resultado** em `Aprovada/` e `Reprovada/`, separadas por etapa, com número, resultado, data e hora no nome e a data/hora escrita na imagem.
- **Calibração em abas**, com planificação por tabuleiro xadrez (distorção da lente k1/k2 + perspectiva) e a aba **Erro de medição**.
- **Tabuleiros para imprimir** em `docs/` e gerador `tools/gerar_tabuleiro.py`.
- **Holding registers configuráveis**: aba própria para escolher o endereço de cada informação, com um registrador para o valor e outro para a situação (aprovada/reprovada) de cada medida. PCD, hexágono e erro de passo foram removidos.
- **Mapa dos holding registers** em imagem (`docs/mapa_holding_registers.png`).
- **Executável de arquivo único** (`tools/gerar_executavel.py`) e atalho `Iniciar Sistema de Visao.bat`.

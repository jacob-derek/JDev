# JDev

![JDev — banner da vitrine](docs/img/banner.png)

Eu fiz o JDev porque uso o computador todos os dias e queria um ambiente que tivesse a minha cara. Gosto de montar as peças do meu jeito; quando uma pronta não combina comigo, prefiro construir a que falta. O JDev reúne meu gerenciador de janelas, desktop, terminal e ferramentas em Linux/X11.

É um projeto pessoal e experimental. Eu uso e testo principalmente no Void Linux com X11. Pode quebrar ou exigir ajustes em outras máquinas; não prometo compatibilidade universal.

![JDev em uso](docs/img/jdev-principal.png)

| JWM sem interface do JDesk | Monitor vertical |
|---|---|
| ![JWM sem JDesk](docs/img/no-ui.png) | ![JDev em monitor vertical](docs/img/vga.png) |

![JDesk e JBar](docs/img/desktop.png)

<p align="center">
  <img src="docs/img/jcat.gif" alt="JCat escaminha" width="180">
</p>

## O que tem nele

| Peça | O que faz |
|---|---|
| **JWM** | Gerencia janelas X11 em mosaico, flutuantes e quatro workspaces. |
| **JDesk** | Organiza painéis de programas no desktop. |
| **JBar** | Mostra workspaces, relógio, volume e estado do JWM; alguns indicadores dependem de bibliotecas opcionais. |
| **JTerm** | Terminal gráfico próprio. A implementação atual usa `jcore/jgrid.py` para desenhar a grade de células em X11. |
| **JCode** | Editor de código com realce de sintaxe. |
| **JShell** | Shell interativo com realce, sugestões e comandos do JDev. |
| **JFiles** | Gerenciador de arquivos com navegação e prévias quando há dependências disponíveis. |
| **JRun** | Abre um campo para executar comandos. |
| **jcore/** | Código compartilhado: mosaico, IPC, temas, ícones, grade e serviços usados pelas peças acima. |
| **TPC** | Compositor experimental em C/X11, iniciado pela sessão quando disponível. |

Há também ferramentas opcionais em `tools/`, como JSlides e JPlayer. Elas têm dependências próprias e não são necessárias para iniciar o ambiente principal.

![JDev em movimento](docs/img/jdev-movimento.gif)

## Como eu uso

Inicio a sessão pelo TTY. O modo padrão sobe tudo menos o JDesk (JWM, JBar, compositor e extras). Com `--desk`, o JDesk entra como fundo; com `--bare`, sobem só o gerenciador de janelas e o essencial de teclado e tela. Os antigos `--no-ui` e `--no-jdesk` continuam valendo como apelidos do padrão.

```bash
~/JDev/start-jwm          # padrão
~/JDev/start-jwm --desk   # com o JDesk
~/JDev/start-jwm --bare   # só o essencial
```

## Instalação e início

Os nomes abaixo são os pacotes do Void que usei como referência. Em outra distribuição, os pacotes equivalentes podem ter outros nomes.

```bash
sudo xbps-install -S xorg-minimal xinit python3 python3-tkinter python3-xlib xrandr git
git clone https://github.com/jacob-derek/JDev.git ~/JDev
cd ~/JDev
python3 -m pip install --user -r requirements.txt
```

Inicie a partir de um TTY, fora de uma sessão X já aberta:

```bash
~/JDev/start-jwm
```

Para iniciar com o JDesk de fundo, ou somente o essencial:

```bash
~/JDev/start-jwm --desk
~/JDev/start-jwm --bare
```

O projeto usa Python 3.10 ou mais recente. `tkinter` vem do sistema. Picom e xwallpaper são opcionais; sem eles, alguns efeitos visuais e o wallpaper configurado não ficam disponíveis. As ferramentas opcionais têm dependências separadas em `requirements-tools.txt`.

## Atalhos essenciais

`Super` costuma ser a tecla Windows.

| Atalho | Ação |
|---|---|
| `Super+Enter` | Abrir terminal |
| `Super+D` | Abrir JRun |
| `Super+E` | Abrir JFiles |
| `Super+H/J/K/L` ou setas | Mover o foco |
| `Super+1..4` | Trocar de workspace |
| `Super+Espaço` | Alternar janela flutuante e mosaico |
| `Super+Shift+Q` | Encerrar o JWM |

No JDesk, `Alt+H/J/K/L` ou as setas movem o foco entre painéis, e `Alt+1..4` troca o workspace do desktop.

## Temas e configuração

O tema pode ser escolhido no ambiente com `JTHEME` ou salvo em `~/.config/jdev/theme`. O script abaixo lista as opções reconhecidas pelo código atual e mostra o tema ativo:

```bash
python3 jcore/jtheme.py
python3 jcore/jtheme.py show
python3 jcore/jtheme.py set void
```

Para uma sessão pontual, por exemplo:

```bash
JTHEME=void ~/JDev/start-jwm
```

O arquivo `jwm-layout` aceita variáveis para ajustar o monitor VGA e o wallpaper. Por exemplo:

```bash
JWM_VGA_MODE=1366x768 JWM_VGA_RATE=60 JWM_VGA_ROTATE=normal ~/JDev/start-jwm
```

`JWM_WALLPAPER=/caminho/imagem.jpg` define uma imagem para os monitores. Os valores e recursos dependem do hardware e dos programas instalados.

## Como as peças se relacionam

`jcore/` guarda os módulos compartilhados e os programas principais. O JWM cuida das janelas X11 e usa o código de mosaico em `jcore/jtile.py`; os programas se comunicam por mecanismos internos como `jcore/jipc.py`.

O JDesk monta os painéis e a JBar apresenta controles e estado do ambiente. O JTerm é um terminal independente; `jcore/jgrid.py` fornece sua superfície gráfica de células em X11. O TPC é um compositor separado, escrito em C em `tpc.c`, que a sessão tenta compilar e iniciar quando o ambiente permite. Ele é experimental e pode ser desativado ou substituído por configuração.

## Estado atual

O JDev é desenvolvido para meu uso e muda conforme eu uso. O caminho principal é Linux/X11; não trato outras plataformas como suportadas. O modo `--bare` tem menos componentes em execução. Dependências opcionais podem retirar recursos, e configurações de monitores, fontes, compositor e pacotes variam de máquina para máquina.

Algumas partes foram feitas com ajuda de IA. A direção do projeto, as escolhas de interface, o gosto, os testes no meu ambiente e as decisões sobre o que entra continuam sendo meus.

## Desenvolvimento e testes

Os testes do projeto podem ser executados com:

```bash
python3 -m unittest discover -s tests -t . -v
```

Há também um script para abrir o JWM em uma sessão Xephyr:

```bash
scripts/xephyr-test.sh
scripts/xephyr-test.sh --desk
scripts/xephyr-test.sh --bare
```

Esse caminho depende de Xephyr e de um ambiente gráfico X11. Eu testo principalmente no meu Void Linux/X11.

## Licença

O JDev está sob a licença [MIT](LICENSE).

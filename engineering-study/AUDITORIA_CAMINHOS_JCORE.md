# Auditoria estática de imports e caminhos do JDev

Data da leitura: 2026-12-22
Escopo: imports Python, execução por caminho, imports dinâmicos, `sys.path`, `PYTHONPATH`, caminhos derivados de `__file__` e lançadores. Esta auditoria não alterou programas nem executou a sessão gráfica.

## Resumo

O problema observado no comando `tema` do JShell tem uma causa concreta: o JShell iniciado pela alias do terminal executa `jcore/JShell.py` diretamente, mas o processo não recebe a raiz do repositório no `PYTHONPATH`. O arquivo tenta importar `jcore.jtheme`; sem a raiz no caminho, o import falha e o JShell configura `jtheme = None`. O comando `tema` então age como se o módulo não estivesse disponível.

O mesmo problema de contexto afeta as aliases diretas `jcode` e `jfiles`. Apontar a alias para o arquivo que agora está em `jcore/` resolve o caminho do arquivo, mas não torna o pacote `jcore` importável.

Na sessão gráfica, `jwm-session` exporta a raiz do repositório em `PYTHONPATH` antes de iniciar o JWM. Isso explica por que um programa pode funcionar no ambiente gráfico e falhar quando iniciado diretamente pelo terminal.

## 1. Causa do comando `tema`

### Caminho do programa

1. A alias `jshell` em `~/.bashrc` executa `/home/jacob/JDev/jcore/JShell.py` diretamente.
2. Quando Python executa um arquivo por caminho, o diretório do arquivo (`JDev/jcore`) vira a entrada inicial de importação. Isso não basta para localizar o pacote `jcore`, cujo diretório pai (`JDev`) precisa estar no caminho.
3. `JShell.py` tenta importar `jcore.jtheme` e captura `ImportError`, deixando `jtheme = None` ([`jcore/JShell.py`](../jcore/JShell.py#L57)).
4. O comando `tema` testa esse valor e retorna a mensagem de módulo ausente ([`jcore/JShell.py`](../jcore/JShell.py#L1613)).

Durante a auditoria, uma simulação do caminho de importação de um script executado com apenas `jcore/` no caminho resultou em `ModuleNotFoundError: No module named 'jcore'`.

### Por que pode funcionar dentro do JWM

[`jwm-session`](../jwm-session#L4) calcula a raiz do projeto em `$HERE` e a exporta em `PYTHONPATH` antes de executar os programas da sessão. Assim, os subprocessos conseguem importar `jcore.*`.

`JShell.importar_ambiente_login()` importa variáveis a partir de um Bash de login, mas é chamada em `main()` depois dos imports do topo do módulo. Não consegue corrigir retroativamente o import inicial de `jcore.jtheme` ([`jcore/JShell.py`](../jcore/JShell.py#L2698), [`jcore/JShell.py`](../jcore/JShell.py#L2809)).

## 2. Efeito nas aliases `jcode` e `jfiles`

As aliases em `~/.bashrc` apontam para `jcore/JCode.py` e `jcore/JFiles.py`. Elas resolvem o local dos arquivos, mas não adicionam a raiz de JDev ao caminho de importação.

- JFiles importa `jcore.jfcore` e `jcore.jprotege` como dependências requeridas ([`jcore/JFiles.py`](../jcore/JFiles.py#L48)). Se a raiz não estiver no caminho, o programa pode encerrar durante a inicialização.
- JCode importa partes de `jcore` opcionalmente. Sem a raiz, pode iniciar com integrações ausentes, por exemplo tema, ícones, status, cursor e JIPC ([`jcore/JCode.py`](../jcore/JCode.py#L59)).
- JTerm importa `jcore.jgrid` diretamente; iniciá-lo sem a raiz disponível pode falhar no import ([`jcore/JTerm.py`](../jcore/JTerm.py#L48)).

O JShell calcula corretamente os arquivos locais `JCODE` e `JFILES` a partir de `APP_DIR` ([`jcore/JShell.py`](../jcore/JShell.py#L61)). Porém, se o próprio JShell foi iniciado sem a raiz no `PYTHONPATH`, seus subprocessos herdam o mesmo ambiente incompleto.

## 3. Contextos de lançamento observados

| Contexto | Como resolve `jcore.*` | Avaliação estática |
|---|---|---|
| Alias de terminal `jshell`, `jcode`, `jfiles` | Executa diretamente um arquivo em `jcore/`; `.bashrc` inspecionado não define `PYTHONPATH` | Caminho de pacote incompleto |
| Sessão JWM | `jwm-session` exporta a raiz do repositório | Correto para imports do pacote |
| Seletor do portal | `jfiles-picker` exporta a raiz antes de executar JFiles/JTerm | Correto para imports do pacote |
| Teste Xephyr | `scripts/xephyr-test.sh` exporta a raiz antes de iniciar JWM | Correto para imports do pacote |
| Ferramentas iniciadas pelo JShell | `rodar_ferramenta()` monta `PYTHONPATH` com `BASE_DIR` | Correto nesse caminho de lançamento |
| Ferramentas iniciadas diretamente | Depende de cada ferramenta preparar `sys.path` ou receber `PYTHONPATH` | Há diferenças entre ferramentas; ver seção 5 |

Os testes importam `tests/_paths.py`, que põe a raiz do repositório e `tools/` no `sys.path`. Isso pode fazer os testes passarem mesmo quando uma execução direta pelo terminal não tem os mesmos caminhos.

## 4. Imports e caminhos de `jcore/`

Os imports internos encontrados nos módulos principais usam formas explícitas, como `from jcore...` e `import jcore...`. Isso combina com `jcore/` como pacote Python.

Os caminhos locais examinados são, em geral, coerentes quando o programa é iniciado no contexto esperado:

- `JFiles.py` procura `JCode.py` no mesmo diretório; ambos ficam em `jcore/` ([`jcore/JFiles.py`](../jcore/JFiles.py#L65)).
- `JTerm.py` localiza `JShell.py` ao lado; ambos ficam em `jcore/` ([`jcore/JTerm.py`](../jcore/JTerm.py#L59), [`jcore/JTerm.py`](../jcore/JTerm.py#L1560)).
- `JDesk.py` deriva a raiz do repositório do próprio arquivo e procura programas em `jcore/` e `tools/` ([`jcore/JDesk.py`](../jcore/JDesk.py#L49), [`jcore/JDesk.py`](../jcore/JDesk.py#L87)).
- `JWM.py` deriva a raiz de `jcore/JWM.py` e chama programas por caminhos sob `JDev/jcore/` ([`jcore/JWM.py`](../jcore/JWM.py#L38), [`jcore/JWM.py`](../jcore/JWM.py#L295)).
- `JDock.py` e `jrcore.py` encontram `JRun.py`/`JTerm.py` na pasta de `jcore/`, compatível com a organização atual ([`jcore/JDock.py`](../jcore/JDock.py#L26), [`jcore/jrcore.py`](../jcore/jrcore.py#L15)).
- `jtheme.py`, `jcursor.py`, `jfcore.py` e JScreens gravam estado em caminhos XDG ou na pasta pessoal. Esses caminhos não dependem de onde o `.py` está; o problema do `tema` é o import do módulo, antes da leitura/gravação da preferência.

Os lançadores de sessão examinados apontam para os arquivos atuais em `jcore/`: `jwm-session`, `start-jwm`, `jfiles-picker` e o script Xephyr. O `jwm-layout` chama `tools/JScreens.py`, que acrescenta a raiz do projeto ao `sys.path` antes de importar `jcore.jcrtc`.

## 5. Outros riscos de localização encontrados

### JDesk e JSlides

`jcore/JDesk.py` tenta `from JSlides import SlidesPane` ([`jcore/JDesk.py`](../jcore/JDesk.py#L52)), mas `JSlides.py` fica em `tools/`. Na sessão observada, `jwm-session` põe a raiz no `PYTHONPATH`, não `tools/`; `JDesk.py` também não acrescenta `tools/` antes desse import. Como a importação é opcional, a falha é capturada e o visualizador embutido pode ficar indisponível sem derrubar o JDesk.

### JClass

`tools/JClass/JClass.py` acrescenta `Path(__file__).resolve().parent.parent`, que é `tools/`, e em seguida tenta importar `jcore.jipc` ([`tools/JClass/JClass.py`](../tools/JClass/JClass.py#L39)). Para o pacote `jcore`, o diretório necessário é a raiz do repositório, um nível acima de `tools/`. O import é opcional e pode falhar no lançamento direto. O caminho iniciado pelo JShell fornece a raiz via `PYTHONPATH`, reduzindo esse problema naquele contexto.

### Outras ferramentas com integração opcional

- `tools/JPlayer.py` também acrescenta `tools/` antes de tentar importar `jcore.jipc`; no lançamento direto, isso não equivale à raiz do pacote. A integração de registro no JIPC é opcional.
- `tools/jrelogio.py` tenta importar `jcore.jhello` para notificação em um callback. A notificação é opcional e a falha é capturada; execução a partir do JShell recebe `PYTHONPATH`, mas a execução direta pode não receber.
- `tools/JScreens.py`, `tools/JCava.py`, `tools/JSprites.py` e `tools/jbrowser/jyt.py` têm lógica explícita para localizar a raiz ou procuram pais do arquivo antes de importar `jcore`.

## 6. Imports dinâmicos e nomes de processos

As chamadas dinâmicas relevantes examinadas usam os nomes de pacote `jcore.jtheme`, `jcore.jhello` e outros `jcore.*`. As recargas de tema do JWM, JBar, JDock, JToast e JShell usam esses módulos de pacote.

`JWM`, JDesk, JFiles, JShell e utilitários também iniciam outros programas por caminho construído. Os caminhos centrais observados apontam para `jcore/`. `jhello.py` e partes do JWM verificam nomes de processo em `/proc`; essas verificações usam nomes como `JWM.py`, não localizam o código-fonte e não são, por si só, caminhos quebrados pela mudança de pasta.

## 7. Estado local observado durante a auditoria

No início da varredura, `git status --short` mostrava:

- `M jwm-session`
- `?? fado/`
- `?? jwm-session.bak-audio`
- `?? tools/jdev-audio-vigia.sh`

Esses itens foram apenas observados. Não foram editados pela auditoria.

## 8. Limites da auditoria inicial

A leitura original foi estática, mais uma verificação isolada da resolução de import do Python. Naquele momento, não foram executados JWM, JShell, JCode, JFiles ou o visualizador JSlides, nem foram rodados testes. As provas posteriores às correções estão descritas na seção 9 e no relatório de implementação.

## 9. Correções aplicadas em 2026-12-22

O acompanhamento desta auditoria adicionou `jdev-python`, um lançador comum para os módulos em `jcore/`. Ele localiza a raiz do checkout, acrescenta-a a `PYTHONPATH` e executa o arquivo do módulo. As aliases `jshell`, `jcode`, `jfiles` e `jterm` usam esse lançador, preservando a execução do programa por caminho e permitindo imports `jcore.*` a partir de qualquer diretório.

Também foram corrigidos o import de `tools.JSlides` no JDesk, a raiz adicionada por JClass e JPlayer, o caminho temporariamente preparado por jrelogio para a notificação opcional, e a chamada de despedida `jtxau` em `start-jwm`. `jwm-session`, `jfiles-picker` e Xephyr já preparam a raiz para seus subprocessos; `jwm-layout` usa o bootstrap local de `tools/JScreens.py`. Esses lançadores foram mantidos nos seus contextos existentes.

As provas e a suíte executadas para essas correções estão registradas no commit que acompanha esta atualização.

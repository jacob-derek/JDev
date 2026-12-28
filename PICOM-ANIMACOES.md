# Animações do TPC e do picom

## TPC (padrão da sessão): abrir/mostrar e mover

Não precisa instalar nem configurar nada: a sessão já sobe o TPC com animações ligadas.

- Abrir, mostrar ou voltar de outro workspace: escala de 160 ms (95,5% → 100%). A escala antiga de 90 ms/3% existia, mas era praticamente invisível.
- Mover num salto isolado (mosaico reorganizando): deslize de 180 ms. No TPC original o deslize nascia desligado (`slide_s = 0` e a sessão não passava `TPC_SLIDE_MS`), por isso matar e relançar o binário antigo só devolvia o transparente, sem animação nenhuma. Arrastar com o mouse e redimensionar não animam, para não atrasar a mão nem deformar página pesada.
- Dock, tela cheia e janela com forma própria ficam fora.
- Desligar tudo na próxima sessão: `TPC_ANIM=0 ~/JDev/start-jwm` (ou exportar `TPC_ANIM=0` antes de subir a sessão; o padrao ja vem ligado no binario, sem precisar mexer no jwm-session).
- Ajustar: `TPC_ABRIR_MS=120` e/ou `TPC_SLIDE_MS=220`; `0` desliga só aquela animação. O TPC limita cada uma a 400 ms.

O TPC não tem vsync de verdade: ele pinta numa grade de 60 quadros/s (`TPC_HZ`) com contrapressão do quadro anterior. Animação de fechar ainda não existe no TPC, porque a janela some antes de ele guardar um retrato dela.

## Picom (só se `JCOMPOSITOR=picom`)

1. Descubra a versão:  `picom --version`
2. Faça backup:        `cp ~/.config/picom/picom.conf ~/.config/picom/picom.conf.bak`
3. Cole no FIM do `~/.config/picom/picom.conf` o bloco que combina com a versão e reinicie a sessão
   (ou `pkill picom; picom --config ~/.config/picom/picom.conf &` para testar). Erro de sintaxe? O picom
   imprime a linha; é só apagar o bloco novo para voltar ao que era.

## Qualquer versão: fade (suave, leve)
```
fading = true;
fade-in-step = 0.07;
fade-out-step = 0.07;
fade-delta = 8;
```

## picom 12 ou mais novo: animações de verdade (use ESTE no lugar do fade acima)
```
animations = (
  { triggers = ["open", "show"];   preset = "appear";          duration = 0.16; scale = 0.94; },
  { triggers = ["close", "hide"];  preset = "disappear";       duration = 0.12; scale = 0.96; },
  { triggers = ["geometry"];       preset = "geometry-change"; duration = 0.14; }
);
```
- `open/show` e `close/hide` também cobrem a troca de workspace (as janelas escondem e aparecem).
- `geometry` anima mover/redimensionar (mosaico reorganizando, janela flutuante arrastada).
- Quer mais calmo? Aumente `duration`; mais "seco"? Reduza. Não gostou? Tire só o bloco.

## Borda da janela (JWM)
O fade da cor da borda ao ganhar/perder foco é do próprio JWM: `JWM_ANIM=0` desliga,
`JWM_ANIM_MS=200` deixa mais lento (padrão 140).

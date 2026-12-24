"""Ordem das abas, sem GTK: abrir, fechar e trocar."""


class Abas:
    def __init__(self):
        self.itens, self.atual = [], -1

    @property
    def ativa(self):
        return self.itens[self.atual] if self.itens else None

    def abrir(self, item):
        """Abre ao lado da ativa e passa para ela."""
        self.atual += 1
        self.itens.insert(self.atual, item)

    def fechar(self, item):
        """Remove a aba. Retorna False quando nao sobra nenhuma."""
        if item in self.itens:
            i = self.itens.index(item)
            del self.itens[i]
            if i < self.atual or self.atual >= len(self.itens):
                self.atual -= 1
        return bool(self.itens)

    def ir(self, indice):
        if 0 <= indice < len(self.itens):
            self.atual = indice

    def ciclar(self, passo):
        if self.itens:
            self.atual = (self.atual + passo) % len(self.itens)

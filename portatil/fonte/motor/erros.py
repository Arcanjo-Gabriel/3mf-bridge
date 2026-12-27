"""Erros com mensagem para pessoas, sem pilhas de execução no resultado."""


class ErroPreparacao(Exception):
    def __init__(self, codigo: str, mensagem: str, detalhes: dict | None = None):
        super().__init__(mensagem)
        self.codigo = codigo
        self.mensagem = mensagem
        self.detalhes = detalhes or {}

    def como_dict(self) -> dict:
        return {"codigo": self.codigo, "mensagem": self.mensagem, **({"detalhes": self.detalhes} if self.detalhes else {})}

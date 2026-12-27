"""Limites conservadores contra ZIP bomba, XML hostil e ficheiros excessivos.

O objetivo não é aceitar todo o ficheiro possível: é falhar cedo e de forma
compreensível antes de consumir memória ou disco desproporcionados.
"""

MAX_FICHEIRO = 512 * 1024 * 1024
MAX_ENTRADAS_ZIP = 5000
MAX_DESCOMPRIMIDO_TOTAL = 768 * 1024 * 1024
MAX_MEMBRO_XML = 64 * 1024 * 1024
MAX_MEMBRO_OUTRO = 256 * 1024 * 1024
MAX_TAXA_COMPRESSAO = 1000
MIN_TAMANHO_PARA_TAXA = 1024 * 1024
MAX_TRIANGULOS_STL = 2_000_000
MAX_NOs_XML = 2_000_000

# Alterar estes valores é possível, mas qualquer aumento deve ser uma decisão
# explícita e documentada no relatório de ameaça do projeto.

# Contribuir para o Preparar 3MF

[English](CONTRIBUTING.md) | **Português**

Obrigado por reservares tempo para melhorar o Preparar 3MF. Relatórios de erros,
correções de documentação, testes, traduções e alterações de código focadas são
todos bem-vindos.

O inglês é a língua canónica dos issues, pull requests, documentação e notas de
release. Contribuições em português também são bem-vindas; os mantenedores podem
traduzi-las ou alinhá-las antes de as integrar.

## Antes de começares

- Procura primeiro issues e pull requests existentes.
- Para uma alteração de comportamento grande, abre um issue ou um pull request
  em rascunho antes de escreveres muito código, para que a abordagem possa ser
  discutida.
- Nunca incluas chaves de API reais, credenciais, dados pessoais, ficheiros 3MF/STL
  do utilizador, pacotes gerados ou conteúdos de `dados/` num issue, commit ou
  pull request.
- Reporta problemas de segurança em privado através do fluxo de avisos de segurança
  do GitHub, e não num issue público.

## Configuração de desenvolvimento

Requisitos: Python 3.12+, Node.js 20+ (apenas para a verificação de sintaxe
JavaScript), Anycubic Slicer Next 2.0.0.7 para os testes de integração Anycubic,
Bambu Studio 02.09.02.65 (opcional) para os testes de integração Bambu e,
opcionalmente, um compilador/toolchain C apenas se a tua plataforma precisar de
um para as wheels.

```bash
git clone <your-fork-url>
cd <repository-directory>
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install -r portatil/fonte/requirements-test.txt
# Para alterações de empacotamento:
python -m pip install -r portatil/fonte/requirements-build.txt
```

A UI web é JavaScript simples em `portatil/fonte/recursos/web/`; não tem
dependências npm em tempo de execução. Não há nenhum `package.json` para instalar.

## Correr os testes

A partir de `portatil/fonte`:

```bash
python -m unittest discover -s testes
```

A suite completa demora cerca de dois minutos na máquina Windows de referência e
contém testes de integração que chamam o Anycubic Slicer Next e o Bambu Studio em
modo headless. Os testes Bambu são saltados quando o Bambu Studio ou os seus
perfis BBL oficiais não estão presentes; a lógica dos adaptadores continua a ser
coberta por testes com fixtures sintéticas. Numa máquina nova, uma falha é mais
provavelmente causada por uma versão diferente do slicer ou por perfis em falta
do que pela ausência do slicer, porque os testes de integração são saltados
quando o slicer necessário não está instalado.

Um teste de migração legado só corre quando existe a pasta histórica
`programa/plugins/dsh-3mf-prep`; essa pasta não está incluída neste repositório.

Subconjunto rápido, sem slicer (também usado pela CI):

```bash
cd portatil/fonte
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_ia.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_motor.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_mcp.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_portatil.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_idiomas.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_marcas.py
PREPARAR3MF_IGNORAR_SLICER=1 python -m unittest discover -s testes -p test_divisao_suportes.py
```

Verificações estáticas:

```bash
python -m compileall -q portatil/fonte/motor portatil/fonte/servidor \
  portatil/fonte/ia portatil/fonte/ponte_slicer portatil/fonte/ferramentas \
  portatil/fonte/testes portatil/fonte/principal.py portatil/fonte/mcp_principal.py \
  portatil/fonte/mcp_servidor.py portatil/fonte/mcp_janela.py
node --check portatil/fonte/recursos/web/idiomas.js
node --check portatil/fonte/recursos/web/app.js
```

A suite de testes usa pastas de dados temporárias (`PREPARAR3MF_DADOS`) e não
toca em dados reais do utilizador, no repositório de perfis do slicer nem numa
impressora. Os testes novos devem seguir o mesmo padrão.

## Estilo de código e convenções do projeto

- **Python:** Python 3.12, biblioteca padrão primeiro, imports explícitos, type
  hints onde clarificam o contrato público. Mantém as funções pequenas e as
  mensagens de erro acionáveis. Os identificadores internos, os nomes das
  ferramentas MCP e os comentários do código estão maioritariamente em
  português; mantém o código novo consistente com o ficheiro que estás a alterar.
- **UI web:** JavaScript simples, sem framework, sem CDN e sem injeção dinâmica de
  HTML. Reutiliza o helper `h(...)` e os padrões existentes de erro/estado.
  Os textos visíveis para o utilizador são mantidos em português, inglês e francês
  em `recursos/web/idiomas.js`. Quando alteras uma string da interface, atualiza
  as traduções correspondentes ou anota as que faltam no pull request.
- **Segurança:** nunca registes, devolvas ou guardes chaves de API em planos,
  relatórios, registos ou saída de testes. Mantém a validação das respostas da IA
  e as proteções SHA-256 ao alterar o comportamento de planear/aplicar/abrir.
  Nada neste projeto pode imprimir ou enviar ficheiros para uma impressora.
- **Caminhos e recursos:** nunca codifiques o diretório pessoal de um
  programador nem um caminho de laboratório. Usa variáveis de ambiente ou os
  helpers existentes de `motor.caminhos`.
- **Material de terceiros:** não adiciones perfis de slicer, fontes, ficheiros de
  modelos ou outros recursos de terceiros incluídos sem verificares a licença e
  atualizares o `THIRD_PARTY_NOTICES.md`.

## Adicionar uma correção ou funcionalidade

1. Cria um branch focado a partir do branch predefinido.
2. Adiciona ou atualiza testes em `portatil/fonte/testes/`. Corre os testes
   relevantes e as verificações estáticas.
3. Atualiza a documentação afetada (README, guia de código-fonte ou docstring).
   Se a alteração afetar planos, validação ou o contrato MCP, explica o impacto
   de compatibilidade no pull request. Quando o conteúdo técnico de um documento
   em inglês muda, atualiza o espelho em português no mesmo pull request.
4. Deixa `dados/`, `.env`, chaves, registos, caches e saída gerada fora do commit;
   o `.gitignore` cobre os caminhos habituais.
5. Abre um pull request com o template e descreve:
   - o que mudou e porquê;
   - como foi testado e em que SO/Python/versão de slicer;
   - eventuais limitações conhecidas ou trabalho de seguimento.

## Checklist de pull request

- [ ] Testes adicionados/atualizados quando apropriado.
- [ ] `python -m compileall` e `node --check` passam.
- [ ] Não estão incluídos segredos reais, caminhos pessoais nem dados do utilizador.
- [ ] O texto visível ao utilizador e a documentação estão atualizados.
- [ ] Os espelhos portugueses da documentação são atualizados quando a fonte
      inglesa muda.
- [ ] A alteração preserva as garantias de “nunca imprimir / nunca alterar o
      original” e as proteções de confirmação para ações MCP.
- [ ] As obrigações de licença de terceiros são respeitadas (ver `THIRD_PARTY_NOTICES.md`).

## Documentação e idioma

O inglês é a língua canónica do README, do guia de contribuição, do código de
conduta, dos avisos de terceiros, dos templates de issues e pull requests e das
notas de release. As versões completas em português dos documentos principais
estão ligadas no topo de cada ficheiro em inglês. Mantém essas traduções
tecnicamente equivalentes à fonte inglesa. Os guias de utilizador empacotados
(`LEIA-ME.txt` e `LEIA-ME-Linux.txt`) podem continuar em português.

## Notas de release

O projeto segue uma abordagem pragmática de versionamento semântico. Descreve as
funcionalidades e correções visíveis ao utilizador no pull request; os
mantenedores atualizam as notas de release em inglês (com uma secção opcional em
português no fim), mantêm exatos os nomes dos artefactos e os hashes SHA-256, e
recompilam os pacotes Windows e Linux numa máquina com Anycubic Slicer Next
2.0.0.7 (e, para a validação Bambu, Bambu Studio 02.09.02.65).

Ao contribuir, concordas que a tua contribuição fica licenciada sob a GNU Affero
General Public License v3.0 (AGPL-3.0), salvo se um ficheiro declarar
explicitamente o contrário. Os recursos de terceiros continuam sob as suas
próprias licenças; consulta `THIRD_PARTY_NOTICES.md`.

# Avisos de terceiros

[English](THIRD_PARTY_NOTICES.md) | **Português**

A GNU Affero General Public License v3.0 (AGPL-3.0) deste repositório cobre o
código e a documentação originais do Preparar 3MF. O material seguinte é de
terceiros ou derivado de software de terceiros e **não** é relicenciado pela
AGPL-3.0.

## Perfis e projetos de referência do Anycubic Slicer Next

- `portatil/fonte/recursos/perfis-slicer/` contém ficheiros JSON de perfis de
  impressora, processo e filamento originários do **Anycubic Slicer Next**
  (família de versões 1.3.x; a entrega foi testada com o Slicer Next 2.0.0.7).
- `portatil/fonte/recursos/referencia-anycubic-0.4-pla.3mf` e
  `portatil/fonte/recursos/projetos-referencia/referencia-anycubic-0.4-pla.3mf`
  são projetos de referência gerados com esses perfis.
- As fixtures de teste em `portatil/fonte/amostras/` e
  `portatil/fonte/testes/fixtures/` podem conter cópias incorporadas desses
  perfis para testes de interoperabilidade.

Estes ficheiros são incluídos para que o código-fonte possa correr e ser testado
quando o Slicer Next não está instalado. Continuam sujeitos à licença e aos termos
upstream do Anycubic Slicer Next e dos seus componentes, incluindo os requisitos
de atribuição. A aplicação também pode ler perfis de uma instalação local do
Anycubic Slicer Next, pelo que as cópias incluídas são opcionais em tempo de
execução. Este projeto não está afiliado nem é apoiado pela Anycubic.

## Perfis e instalação do Bambu Studio

- O Preparar 3MF **não** inclui ficheiros JSON de perfis de impressora, processo ou
  filamento da Bambu Lab/Bambu Studio. O adaptador Bambu lê os perfis oficiais da
  instalação do Bambu Studio já presente no computador do utilizador (tipicamente
  `resources/profiles/BBL/` e a pasta `system/BBL/` do utilizador); apenas os lê.
- `bambu-studio.exe` e `BambuStudio.dll` não são distribuídos com este projeto.
  Quando o utilizador pede fatiamento ou abertura, a aplicação chama o executável
  instalado localmente; nunca envia um ficheiro para uma impressora.
- A amostra `bambu-multicor-pintado.3mf` em `amostras/` e quaisquer fixtures de
  teste que contenham definições incorporadas são material de teste de
  interoperabilidade. Não são relicenciados pela AGPL-3.0 e continuam sujeitos
  aos termos das ferramentas que os produziram.

Bambu Lab, Bambu Studio e nomes relacionados são marcas dos respetivos donos. Este
projeto não está afiliado nem é apoiado pela Bambu Lab. Redistribuir perfis do
Bambu Studio num pacote exige verificar a licença e a permissão upstream; até
que isso seja confirmado, a aplicação depende deliberadamente da instalação local
do utilizador.

## Perfis e instalação do OrcaSlicer

- O Preparar 3MF **não** inclui perfis de impressora, processo ou filamento do
  OrcaSlicer, pacotes `*.opc`, ativos de fabricantes nem o executável do
  OrcaSlicer. Os adaptadores Creality, Prusa, Elegoo e Voron leem os perfis
  oficiais da instalação do OrcaSlicer já presente no computador do utilizador
  (tipicamente `resources/profiles/<Vendor>.opc` e
  `OrcaFilamentLibrary.opc`); apenas os leem. Os JSON temporários derivados
  desses perfis são criados apenas na pasta de trabalho da aplicação para
  fatiamento local.
- O OrcaSlicer é distribuído sob a GNU Affero General Public License v3.0
  (ver o respetivo `LICENSE.txt`). Os nomes, perfis e material relacionado
  continuam sujeitos à licença upstream, aos requisitos de atribuição e aos
  direitos de marca dos respetivos donos. Este projeto não está afiliado nem é
  apoiado pelo OrcaSlicer nem pelas marcas de impressoras.
- Redistribuir o OrcaSlicer ou perfis/pacotes oficiais incluídos exige verificar
  as licenças e permissões upstream. Até isso ser confirmado, a aplicação
  depende deliberadamente da instalação local do utilizador.

## Pacotes Python

O código-fonte usa o SDK `mcp` do Python (`mcp==2.3.0`) para o servidor MCP por
`stdio`. As compilações usam o PyInstaller (`pyinstaller==6.22.3`) e os respetivos
hooks. Cada pacote é distribuído sob a sua própria licença; consulta os metadados
do pacote instalados pelo pip (`pip show mcp pyinstaller`) e os projetos upstream
para os textos completos. As ferramentas opcionais de validação e aceitação usam
PyYAML e Selenium; não são necessárias para correr a aplicação nem a suite de
testes principal.

## earcut (triangulação de polígonos)

`portatil/fonte/motor/earcut.py` é um porte em Python compacto e sem dependências do
algoritmo de ear-clipping do **Mapbox earcut**
(<https://github.com/mapbox/earcut>). É usado apenas para triangular as tampas
planas dos cortes e as aberturas dos conectores. O Mapbox earcut é distribuído sob
a licença ISC:

> Copyright (c) 2016, Mapbox
>
> Permission to use, copy, modify, and/or distribute this software for any
> purpose with or without fee is hereby granted, provided that the above
> copyright notice and this permission notice appear in all copies.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
> WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
> MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
> ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
> WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
> ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
> OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

O texto da licença ISC é reproduzido no original inglês, que é a versão
autêntica. O próprio porte é licenciado com o resto deste repositório sob a
AGPL-3.0; o aviso ISC acima é mantido para o algoritmo upstream.

## Ferramentas de compilação e empacotamento

A compilação do AppImage para Linux usa `appimagetool` e um runtime AppImage de
tipo 2. Não estão incluídos neste repositório e continuam sob as suas próprias
licenças.

## Fornecedores de inteligência artificial

A integração opcional com IA comunica com as APIs públicas da OpenAI, Anthropic,
Google Gemini, DeepSeek e OpenRouter quando o utilizador fornece uma chave. Os
nomes e as APIs dos fornecedores pertencem aos respetivos donos. Não está incluído
nenhum SDK de fornecedor nem nenhuma chave.

## Harnesses

DeepSeek Harness, Claude Code e Antigravity são clientes externos opcionais. A
pasta `plugin/` contém apenas configuração para uma ligação MCP ao DeepSeek
Harness. Esses produtos e os respetivos nomes pertencem aos seus donos; este
projeto não está afiliado nem é apoiado por eles.

## Fixtures de teste

Algumas fixtures de teste contêm chaves de exemplo como `sk-teste-...`. Não são
credenciais reais e não podem ser usadas para aceder a nenhum serviço.

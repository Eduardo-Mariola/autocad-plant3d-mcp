# Ferramentas propostas — AutoCAD MCP / Plant 3D

Catálogo das ferramentas do servidor: o que já está implementado e o que ainda é proposta. O P&ID
nativo (`pid_native` e `pid_qa`) tem guia próprio em [docs/pid-native.md](docs/pid-native.md).

## Situação atual

| Grupo | Ferramenta | Situação |
|---|---|---|
| P&ID nativo: equipamentos, linhas, grupos de linha, conectores, tags e rótulos pela API do Plant 3D | `pid_native` | ✅ implementado |
| Verificações de P&ID no banco do projeto e na folha, roteador ortogonal, planos de renumeração | `pid_qa` | ✅ implementado |
| Consultas de leitura ao projeto e ao modelo 3D (grupos A a E) | `plant3d` | ✅ implementado, exceto E4 |
| Tags do P&ID (F1) | — | proposta |
| Extração de P&ID legado em PDF (grupo G) | `pnid` | ✅ G1; G2 e G3 parciais; demais propostas |
| Specs e catálogos (grupos H, I e J) | `specgen` | ✅ I1, J1 e J4; demais parciais ou propostas |

---

## Fase 1 — Consulta de dados (somente leitura)

A primeira fase cobre só **consulta**: ler e interrogar os dados de um modelo Plant 3D sem
modificá-lo. Essas ferramentas leem direto os bancos SQLite do projeto (`.dcf`, `.pspc`) com Python,
sem o plugin .NET e sem o AutoCAD aberto.

### Por que começar só com consulta

1. **Risco zero para o modelo.** Tudo é leitura: não há como corromper o banco do projeto nem os DWG.
2. **Valor imediato.** A maior parte do trabalho manual no Plant 3D é *extrair e conferir dados*
   (line list, lista de válvulas, levantamentos, checagens de coerência), justamente o que um
   assistente que "lê o modelo" resolve em segundos.
3. **Base para as fases seguintes.** As ferramentas de escrita reaproveitam os mesmos leitores.

### O modelo de dados do Plant 3D

Um projeto Plant 3D combina **geometria** com um **banco de dados do projeto**:

- **Projeto** — definido pelo `Project.xml`. Agrupa os DWG por tipo: **P&ID**, **modelo 3D**
  (tubulação), **isométricos** e **ortográficos**, além de relatórios e especificações.
- **Banco do projeto** — SQLite (`.dcf`) ou SQL Server. Guarda as propriedades de cada componente:
  cada objeto do desenho está **vinculado** a uma linha do banco pelo `DataLinksManager`.
- **Classes de objeto** — Pipe, Fitting (curvas, tês, reduções), Valve, Flange, Instrument,
  Pipe Support, Equipment, Nozzle… cada uma com seu conjunto de propriedades.
- **Propriedades que o engenheiro mais consulta:** `LineNumberTag` (número da linha), `Service`
  (fluido), `SpecName` (especificação de tubulação), `NominalDiameter`/`Size`, material, tipo e
  espessura de isolamento, `Tag` de equipamento ou instrumento, fabricante, modelo, tipo de
  extremidade, pressão e classe nominal.
- **Especificações (`.pspx`)** — catálogo de tubulação do projeto: que componentes cada classe de
  tubulação admite.
- **P&ID** — os diagramas têm seus próprios tags de ativo e de linha, que *deveriam* coincidir com
  o modelo 3D.

**Acesso:** os bancos do projeto (`Piping.dcf`, `ProcessPower.dcf`…) e os catálogos de specs
(`Spec Sheets\*.pspc`) são **SQLite comuns**. As consultas os abrem com o `sqlite3` do Python em
modo somente leitura (`mode=ro`).

O plugin .NET (`PlantMcpDispatch.dll`) fica para o que o SQLite não alcança: **escrever** na sessão
viva do AutoCAD e **localizar** objetos no desenho (handles e GUIDs só vêm pelo `DataLinksManager`).
O AutoLISP não acessa as APIs do Plant 3D (`Autodesk.ProcessPower.*`).

### Catálogo de consultas

Agrupadas por tipo de dado. Cada uma devolve JSON estruturado, que o Claude apresenta em tabela ou
resumo; `plant3d export` grava qualquer listagem em CSV ou XLSX.

#### A · Estrutura do projeto e desenhos

- **A1. Projeto aberto** — ✅ `detect_project`: identifica o projeto Plant 3D aberto no AutoCAD (ou
  o indicado em `project`). `list_projects` lista os projetos sob uma pasta raiz.
- **A2. Lista de desenhos** — ✅ `list_drawings`: desenhos do projeto classificados por tipo
  (`pid`, `3d_model`, `isometric`, `ortho`, `spec_sheet`, `folder`).

#### B · Componentes e linhas

- **B1. Line list** — ✅ `list_lines`: uma linha por número de linha válido (`LineNumberTag` não
  nulo, não vazio e diferente de `?`). As propriedades da linha (serviço, spec, diâmetro,
  isolamento) vêm da tabela `P3dLineGroup`, com o tag normalizado (TRIM + UPPER);
  `PipeRunComponent.Service` não é usado porque se contamina com ramais (por exemplo `"AC,P"`).
  Specs e diâmetros reais vêm de `EngineeringItems`, com os tamanhos **separados por unidade**
  (in/mm). `model_dwgs` informa o DWG do modelo 3D onde a linha está. Como o esquema de
  `P3dLineGroup` varia por projeto, a consulta usa `PRAGMA table_info` e avisa em `notes` quando
  falta coluna. Parâmetros: `ignore_specs` e `limit` (padrão 50; 0 = sem limite). Não informa o P&ID
  de origem da linha. `line_summary` dá o resumo por linha (componentes, spools, serviços, specs e
  diâmetros).
- **B2. Lista de componentes** — ✅ `list_components`: `PipeRunComponent` ⨝ `EngineeringItems` por
  `PnPID`, com filtros opcionais `classes` (`pipe`, `valve`, `fitting`, `flange`, `instrument`,
  `support` ou o `PartCategory` literal), `line`, `spec`, `size` (`{"value", "unit"}` — exige a
  unidade e não mistura in com mm) e `limit`. Devolve `by_class` e cada componente com `pnpid`,
  classe, tag, descrição, spec, tamanho e linha.
- **B3. Detalhe de um componente** — ✅ `get_component`: todas as propriedades de um objeto, por
  `pnpid` ou por tag, com o DWG e o handle.
- **B4. Lista de equipamentos** — ✅ `list_equipment`: tag, tipo, número, área e bocais (ligados
  pelo `AssetOwnership`).
- **B5. Lista de válvulas** — ✅ `list_valves`.
- **B6. Lista de instrumentos** — ✅ `list_instruments`.

As consultas identificam cada componente por `PnPID` e propriedades. Para **localizá-lo no
desenho**, `locate` usa o plugin e destaca o objeto no modelo.

#### C · Especificações e catálogo

- **C1. Specs do projeto** — ✅ `list_specs`: cruza as specs **usadas** no modelo (com a contagem de
  componentes) com as **disponíveis** no catálogo (`.pspc` em `Spec Sheets`).
- **C2. Conteúdo de uma spec** — ✅ `spec_contents`: componentes que a spec admite (classe,
  descrição, tamanho, schedule, material).

#### D · Levantamento de materiais (BOM / MTO)

- **D1. BOM** — ✅ `bom`: componentes agregados por classe, spec, tamanho e descrição, com a
  quantidade (contagem, não comprimento).
- **D2. Comprimento de tubulação** — ✅ `pipe_length`: soma os comprimentos reais dos tubos por
  linha, spec ou diâmetro, com a unidade lida do projeto.
- Também: ✅ `weld_list` (soldas) e ✅ `bolt_gasket_list` (parafusos e juntas).

#### E · Qualidade e coerência dos dados

Detectam problemas e **relatam**; não corrigem.

- **E1. Componentes sem número de linha** — ✅ `find_untagged`: `LineNumberTag` nulo, vazio ou `?`,
  com desdobramento por classe e por spec.
- **E2. Validação de specs** — ✅ `validate_specs`: cruza `Piping.dcf` com os catálogos `.pspc` e
  aponta spec diferente da Required Spec da linha, specs misturadas numa mesma linha, spec vazia,
  spec sem `.pspc` no catálogo e material ou schedule fora do catálogo.
- **E3. Propriedades faltando** — ✅ `find_missing_properties`: componentes sem as propriedades
  obrigatórias da sua classe, segundo um perfil configurável.
- **E4. Coerência P&ID ↔ 3D** — proposta: comparar números de linha e tags entre os P&IDs e o modelo
  3D, apontando o que existe num lado e não no outro, ou com propriedades diferentes. É uma das
  conferências mais caras de fazer à mão.

#### F · P&ID

- **F1. Tags do P&ID** — proposta: listar os tags de ativo e de linha dos desenhos P&ID, com classe e
  desenho de origem, como base para o cruzamento E4. O `pid_qa` já aponta tags duplicados e
  incompletos por folha.

---

## Fase 2 — P&ID legado e especificações

Dois focos: **extrair informação de P&IDs** que não são nativos do Plant 3D (PDF com camada de
texto vetorial, lida sem OCR) e **explorar e gerar especificações e catálogos** a partir de um
piping class em Excel.

### G · Extração de P&ID em PDF

- **G1. Line list do PDF** — ✅ `pnid line_list`: número da linha, diâmetro e serviço de cada folha,
  com a cobertura e saída em CSV ou XLSX.
- **G2. Válvulas e instrumentos** e **G3. equipamentos** — parcial: `line_list` com `bonus=true`
  acrescenta instrumentos e equipamentos (melhor esforço).
- **G4. Pontos de atenção** — proposta: marcar notas como "linha cortada", "fora de serviço" e
  flanges cegos para revisão.
- **G5. Continuidade entre folhas** — proposta: reconstruir a continuidade das linhas pelas
  referências entre folhas.
- **G6. Registro de desenhos** — proposta: ler o carimbo (número, revisão, data, escala) de todos os
  PDFs e montar o índice de desenhos.
- **G7. Pasta inteira** — proposta: processar uma pasta de P&IDs e consolidar os registros.
- **G8. Busca em linguagem natural** — proposta: "em que folhas aparece a linha de 8\" de H2?".

Risco: o texto do PDF sai sem ordem espacial confiável. Para line lists precisas é preciso extrair a
**posição** de cada texto (viável com PyMuPDF) e validar num caso real.

### H · Consulta de specs e catálogos (sobre o Excel)

Todas propostas:

- **H1.** Consulta em linguagem natural ("que válvula uso em 3\" nesta classe?", "que schedule leva
  o tubo de 6\"?").
- **H2.** Branch table: "como ligo uma derivação de 2\" num coletor de 6\"?" (por exemplo
  `W` = weldolet, `SK` = sockolet, `RT1` = tê de redução).
- **H3.** Tradução entre código do item, L-code e descrição, material e rating.
- **H4.** BOM/MTO a partir de uma line list e da classe, usando a branch table.
- **H5.** Tabela de limites de pressão e temperatura da spec.

### I · Cruzamentos e validação

- **I1. Spec oficial × Plant 3D** — ✅ `specgen compare_export`: confere se cada componente do
  documento oficial existe no *Spec Data* do Plant 3D e se material, schedule e rating coincidem.
- **I2. Lacunas de spec** — parcial: `specgen analyze` lista as peças do piping class sem
  correspondência nos catálogos.
- **I3. Revisão de texto** — proposta: normalizar erros de digitação nos dados da spec.
- **I4. P&ID × spec** — proposta: para cada linha do P&ID (diâmetro e serviço), conferir se a classe
  cobre esse tamanho e essa variante de material.
- **I5. Diferença entre revisões** — proposta: comparar dois exports ou duas revisões de spec.

### J · Geração de especificações Plant 3D (`.pspc` / `.pspx`)

Uma spec não inventa peças: ela **seleciona peças de um catálogo `.pcat`**. Por isso o caminho é
interpretar o piping class, casar cada linha com as peças do catálogo e só então escrever a spec.

- **J1. Interpretar o piping class** — ✅ `specgen analyze`: lê o Excel, casa contra os catálogos com
  nível de confiança (`ALTA`, `MEDIA`, `SUSTITUCION`, `BAJA`) e devolve a cobertura e as lacunas.
- **J2. Branch table** — parcial: o `specgen build` aproveita a branch table de uma spec modelo
  (`template_pspc`).
- **J3. Planilha de revisão** — parcial: o `specgen build` gera `REVISION_MATCHING.xlsx` com o
  casamento peça a peça.
- **J4. Escrever a spec** — ✅ `specgen build`: gera `.pspc` + `.pspx` com verificação de
  integridade; `extend_catalog` amplia cópias dos catálogos com as variantes de hidrogênio (-H2).
  Os catálogos de entrada nunca são alterados.

---

## P&ID nativo — próximas propostas

O que já existe está em [docs/pid-native.md](docs/pid-native.md). Propostas a partir dos limites
encontrados no uso:

- **K1. Correção automática de rótulos** — usar o `pid_qa audit_sheet` para afastar os textos que
  ficam sobre linhas, como o tamanho da válvula de três vias em cima do ramal de baixo.
- **K2. Rótulos nativos** — criar por automação anotações nativas do Plant 3D, que acompanhem uma
  mudança de tag; os rótulos criados hoje por automação não são nativos (`IsPnIDAnnotation = false`).
- **K3. Pareamento de conectores entre folhas** — `OffPageConnectionManager.Connect` devolve
  `eNotImplementedYet` para a maioria dos pares no Plant 3D 2027; retomar quando a API permitir.

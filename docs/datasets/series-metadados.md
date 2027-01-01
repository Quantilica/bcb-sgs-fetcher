---
dataset:
  id: "series-metadados"
  fonte: "bcb-sgs"
  titulo: "Metadados das séries do BCB SGS"
  resumo: "Cadastro completo das séries do SGS (nome, temas, periodicidade, unidade, fonte divulgadora, metodologia e formatos de divulgação) extraído por raspagem HTML."
  orgao: "Banco Central do Brasil (BCB)"
  pagina_oficial: "https://www.bcb.gov.br/estatisticas/tabelaestatistica"
  licenca: "Open Data Commons Open Database License (ODbL); https://www.bcb.gov.br/estatisticas/tabelaestatistica"
  periodicidade: "mensal (particionado por mês em `bcb-sgs_YYYY-MM/metadata/`)"
  cobertura: {inicio: "2026-12", fim: em-curso}
  unidade: "uma série cadastrada no SGS"
  granularidade: {espacial: "não se aplica", temporal: "retrato por mês de coleta"}
  formato_bruto: "JSON combinado `{id:06d}.json` e quadros HTML brutos `{id:06d}_basic.html` / `{id:06d}_full.html` em cp1252 (sem charset declarado)"
  lake: {estado: so-bruto, particoes: [], chave: [], colunas: null}
  dados_pessoais: "nenhum"
  eras: []
  revisado_em: "2026-12-07"
  versao_fetcher: "0.17.0"
---

# Metadados das séries do BCB SGS

## Resumo

Metadados cadastrais e metodológicos de todas as séries ativas e desativadas do Sistema Gerenciador de Séries Temporais (SGS/BCB), combinando os dados básicos (`SeriesMetadataBasic`) e a ficha estendida (`SeriesMetadataFull`).

## Ficha técnica

<!-- gerado:ficha -->

| Campo | Valor |
|---|---|
| Dataset | `bcb-sgs/series-metadados` |
| Órgão | Banco Central do Brasil (BCB) |
| Página oficial | https://www.bcb.gov.br/estatisticas/tabelaestatistica |
| Licença | Open Data Commons Open Database License (ODbL); https://www.bcb.gov.br/estatisticas/tabelaestatistica |
| Periodicidade | mensal (particionado por mês em `bcb-sgs_YYYY-MM/metadata/`) |
| Cobertura | 2026-12 a em-curso |
| Unidade (uma linha) | uma série cadastrada no SGS |
| Granularidade | espacial: não se aplica; temporal: retrato por mês de coleta |
| Formato bruto | JSON combinado `{id:06d}.json` e quadros HTML brutos `{id:06d}_basic.html` / `{id:06d}_full.html` em cp1252 (sem charset declarado) |
| Estado no lake | so-bruto |
| Partições | — |
| Chave | — |
| Colunas | — |
| Unidades de medida | — |
| Dados pessoais | nenhum |
| Eras | nenhuma |
| Revisado em | 2026-12-07 |
| Versão do fetcher | 0.17.0 |

## Origem e coleta

- Origem: interface web do SGS (`www3.bcb.gov.br/sgspub/`). O comando `catalogo sync` percorre a árvore de grupos, baixa a lista de séries desativadas, extrai os identificadores para `ids.txt` e coleta os dois quadros de metadados por série em `<output>/bcb-sgs_YYYY-MM/metadata/`.
- Em lote (`catalogo sync` / `metadata-bulk`), o fetcher grava os HTMLs originais (`{id:06d}_basic.html`, `{id:06d}_full.html`) e o JSON consolidado (`{id:06d}.json`). O comando individual (`series metadata`) grava só o JSON consolidado.
- Os quadros não declaram charset e são lidos como cp1252 (aspas curvas, travessões, marcadores e euro); os cinco bytes sem definição no cp1252 valem o caractere latin-1. O JSON é UTF-8.
- Até a versão 0.17.2 a leitura era latin-1, e esses caracteres saíam como controles (U+0080 a U+009F) em nomes, temas, abreviações, descrições e metodologia. Os metadados baixados antes não mudam: quem compara textos entre meses vê a correção como mudança.
- A extração em lote utiliza detecção de sessão expirada e comparação de identificador retornado (`SeriesMismatchError`), reabrindo a sessão quando o servidor entrega outra série em resposta com estado compartilhado.

## Conteúdo

- Reúne a identificação da série (`series_id`, `name`, `name_english`), hierarquia temática, unidade de medida, periodicidade, datas inicial/final registradas no catálogo e notas textuais de metodologia e origem.

## Variáveis

| Coluna no lake | Na fonte | Tipo | Descrição | Unidade / códigos | Período |
|---|---|---|---|---|---|
| `series_id` | Código SGS | inteiro | Identificador numérico único da série | código positivo | todo |
| `name` | Nome | texto | Nome completo em português | — | todo |
| `name_abbreviated` | Nome abreviado | texto | Nome resumido da série | — | todo |
| `name_english` | Nome em inglês | texto | Denominação em inglês, quando disponível | — | todo |
| `name_english_abbreviated` | Nome abreviado (inglês) | texto | Nome resumido em inglês, quando disponível | — | todo |
| `theme_hierarchy` | Caminho na árvore de temas | lista de textos | Hierarquia temática da série na árvore do SGS | — | todo |
| `frequency` | Periodicidade | texto | Periodicidade oficial declarada (ex.: `Diária`, `Mensal`) | texto | todo |
| `unit` | Unidade | texto | Unidade de medida oficial (ex.: `u.m.c./dia`, `% a.a.`) | — | todo |
| `source` | Fonte | texto | Instituição produtora/divulgadora original | — | todo |
| `start_date` | Data início | data (`YYYY-MM-DD`) | Data da primeira observação registrada no cadastro | ISO-8601 | todo |
| `end_date` | Data fim | data (`YYYY-MM-DD`) | Data da última observação registrada no cadastro | ISO-8601 | todo |
| `series_type` | Tipo | texto | Classificação da série no SGS | — | todo |
| `precision` | Casas decimais | inteiro | Precisão numérica declarada | inteiro | todo |
| `min_value` | Valor mínimo | decimal/float | Menor valor observado segundo o cadastro | conforme `unit` | todo |
| `max_value` | Valor máximo | decimal/float | Maior valor observado segundo o cadastro | conforme `unit` | todo |
| `manager_owner` | Gestor / responsável | texto | Área responsável no Banco Central | — | todo |
| `special` | Série especial | booleano | Indica restrição ou tratamento especial na divulgação | — | todo |
| `formula` | Fórmula | texto | Fórmula de cálculo de séries derivadas, se aplicável | — | todo |
| `primitive_series` | Série primitiva | texto | Referência à série base de origem | — | todo |
| `warning_message` | Aviso | texto | Mensagem de advertência cadastrada no portal | — | todo |
| `last_update` | Última atualização | data (`YYYY-MM-DD`) | Data da última atualização da página de metadados no SGS | ISO-8601 | todo |
| `provider_data` | Quadro Dados do divulgador | lista de pares `{field, value}` | Campos da tabela do divulgador | — | todo |
| `description` | Quadro Descrição | lista de registros `{section, field, value}` | Definição conceitual, abrangência e notas | — | todo |
| `methodology` | Quadro Metodologia | lista de pares `{field, value}` | Notas metodológicas e regras de apuração | — | todo |
| `dissemination_formats` | Quadro Formatos de divulgação | lista de `{format_type, field, value}` | Formatos disponibilizados pelo BCB | — | todo |

## No lake

- Este conjunto permanece atualmente com `estado: so-bruto` neste repositório: os arquivos ficam em `<output>/bcb-sgs_YYYY-MM/metadata/{id:06d}.json` (e respectivos HTMLs brutos).

## Cuidados de uso

- **Estado de sessão no portal SGS.** As páginas HTML antigas (`sgspub`) reutilizam estado na sessão HTTP e podem ficar indisponíveis (`502`) em janelas de pico; o parser valida o identificador recebido antes de gravar.
- **Catálogo particionado por mês.** Cada mês gera uma pasta `bcb-sgs_YYYY-MM`; coletas retomadas dentro do mesmo mês reaproveitam séries já baixadas com `--skip-existing`.

## Exemplos

Ler e inspecionar um arquivo JSON de metadados já parseado:

```python
import json
from pathlib import Path

meta = json.loads(Path("./dados/bcb-sgs_2026-12/metadata/000001.json").read_text())
print(meta["name"], meta["unit"], meta["frequency"])
```

## Referências

- [Portal SGS — Tabelas Estatísticas (BCB)](https://www.bcb.gov.br/estatisticas/tabelaestatistica)
- [Dados Abertos do Banco Central](https://dadosabertos.bcb.gov.br/)

# BCB SGS (`bcb-sgs`)

O `bcb-sgs-fetcher` coleta os dados (valores históricos via API JSON) e os metadados completos (por raspagem HTML) do **Sistema Gerenciador de Séries Temporais (SGS)** do Banco Central do Brasil. Até o momento os dados são preservados em formato bruto versionado (JSON e HTML, sem conversão direta para Parquet neste pacote).

| Dataset | O que é | Origem | Página |
|---|---|---|---|
| `series-valores` | Observações das séries temporais do SGS (`data`, `valor`) | API JSON `api.bcb.gov.br` | [series-valores](datasets/series-valores.md) |
| `series-metadados` | Ficha cadastral, descrição, metodologia e formatos de divulgação por série | Portal HTML `www3.bcb.gov.br/sgspub` | [series-metadados](datasets/series-metadados.md) |

## Como o Banco Central publica

- Os valores das séries ficam na API JSON pública (`https://api.bcb.gov.br/dados/serie/bcdata.sgs.{id}/dados?formato=json`). Séries diárias sofrem truncamento na consulta irrestrita e são coletadas em janelas ano a ano de trás para frente.
- Os metadados oficiais não têm endpoint REST estruturado; o fetcher extrai árvore de grupos, séries desativadas e os quadros HTML básicos e completos de cada série.
- Cada coleta preserva os arquivos brutos versionados por carimbo temporal e manifesto SHA-256 lateral (`.manifest.json`).

## Licença e uso

Dados públicos do Banco Central do Brasil divulgados sob a **Open Data Commons Open Database License (ODbL)** conforme o registro do ecossistema Quantilica e o portal oficial (`https://www.bcb.gov.br/estatisticas/tabelaestatistica`).

## Como os conjuntos se relacionam

- `series-valores` grava observações em `<raiz>/data/series_{id}@{YYYYMMDDTHHMMSS}.json`; `series-metadados` grava o cadastro e os metadados em `<raiz>/bcb-sgs_{YYYY-MM}/metadata/{id:06d}.json`.
- Os dois conjuntos se ligam pelo código numérico da série (`series_id`, id inteiro no SGS). Unidade de medida, periodicidade, fonte divulgadora e fórmulas existem apenas em `series-metadados`.

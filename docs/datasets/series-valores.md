---
dataset:
  id: "series-valores"
  fonte: "bcb-sgs"
  titulo: "Valores das séries temporais (BCB SGS)"
  resumo: "Observações históricas de taxas, índices e indicadores econômicos publicadas pela API JSON do SGS/BCB."
  orgao: "Banco Central do Brasil (BCB)"
  pagina_oficial: "https://www.bcb.gov.br/estatisticas/tabelaestatistica"
  licenca: "Open Data Commons Open Database License (ODbL); https://www.bcb.gov.br/estatisticas/tabelaestatistica"
  periodicidade: "diária (varia por série: diária, mensal, trimestral, anual ou irregular)"
  cobertura: {inicio: "1900", fim: em-curso}
  unidade: "uma observação (série × data de referência)"
  granularidade: {espacial: "nacional / institucional (conforme definição de cada série)", temporal: "diária a anual (conforme a série)"}
  formato_bruto: "JSON em UTF-8 (`list[SeriesPoint]` / dicts `{\"series_id\", \"date\", \"date_end\", \"value\"}` gravados em `data/series_{id}@{YYYYMMDDTHHMMSS}.json`)"
  lake: {estado: so-bruto, particoes: [], chave: [], colunas: null}
  dados_pessoais: "nenhum"
  eras: []
  revisado_em: "2026-12-07"
  versao_fetcher: "0.17.0"
---

# Valores das séries temporais (BCB SGS)

## Resumo

Observações históricas das séries do Sistema Gerenciador de Séries Temporais (SGS) do Banco Central do Brasil, obtidas pela API JSON pública e preservadas em snapshots versionados por data e hora de coleta.

## Ficha técnica

<!-- gerado:ficha -->

| Campo | Valor |
|---|---|
| Dataset | `bcb-sgs/series-valores` |
| Órgão | Banco Central do Brasil (BCB) |
| Página oficial | https://www.bcb.gov.br/estatisticas/tabelaestatistica |
| Licença | Open Data Commons Open Database License (ODbL); https://www.bcb.gov.br/estatisticas/tabelaestatistica |
| Periodicidade | diária (varia por série: diária, mensal, trimestral, anual ou irregular) |
| Cobertura | 1900 a em-curso |
| Unidade (uma linha) | uma observação (série × data de referência) |
| Granularidade | espacial: nacional / institucional (conforme definição de cada série); temporal: diária a anual (conforme a série) |
| Formato bruto | JSON em UTF-8 (`list[SeriesPoint]` / dicts `{"series_id", "date", "date_end", "value"}` gravados em `data/series_{id}@{YYYYMMDDTHHMMSS}.json`) |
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

- Origem: endpoint `https://api.bcb.gov.br/dados/serie/bcdata.sgs.{series_id}/dados?formato=json` (ou `/ultimos/20` quando especificado).
- No bruto, cada série fica em `data/series_{id}@{YYYYMMDDTHHMMSS}.json` com manifesto lateral `.manifest.json` contendo SHA-256 e metadados de proveniência (`last_observation`). Reexecuções no mesmo dia nunca sobrescrevem capturas anteriores.
- Séries de frequência diária (`D`) são consultadas em janelas anuais retroativas a partir do ano corrente até atingir resposta vazia ou `404` (guarda inferior em 1900).

## Conteúdo

- Cada arquivo contém todas as observações disponíveis da série na data da captura (`SeriesPoint`: `series_id`, `date`, `date_end`, `value`).
- Valores numéricos são preservados com precisão exata em texto decimal no JSON (`Decimal` no modelo Python), preservando `null` quando ausentes.

## Variáveis

| Coluna no lake | Na fonte | Tipo | Descrição | Unidade / códigos | Período |
|---|---|---|---|---|---|
| `series_id` | parâmetro `{series_id}` na URL | inteiro | Código identificador único da série no SGS/BCB | código positivo | todo |
| `date` | `data` | data (`YYYY-MM-DD`) | Data de referência da observação (`DD/MM/YYYY` convertida para ISO) | ISO-8601 | todo |
| `date_end` | `datafim` | data (`YYYY-MM-DD`) | Data final do período da observação, quando publicada pela API | nulo quando ausente | todo |
| `value` | `valor` | texto decimal (`Decimal`) | Valor observado na data de referência | depende de cada série (ver `series-metadados`) | todo |

## No lake

- Este conjunto permanece atualmente com `estado: so-bruto` neste repositório: o `bcb-sgs-fetcher` não possui comando próprio de conversão Parquet; os arquivos ficam no layout bruto `data/series_{id}@{YYYYMMDDTHHMMSS}.json`.

## Cuidados de uso

- **Unidade e escala dependem da série.** Percentuais ao dia, ao mês ou ao ano, índices e valores monetários aparecem na mesma estrutura; consulte `series-metadados` antes de comparar ou agregar.
- **Revisões retroativas.** O Banco Central retifica séries passadas sem alterar datas; mantenha a versão mais recente (`latest_series_file`) para análises correntes ou compare snapshots antigos para auditoria.
- **Séries desativadas ou especiais.** Algumas séries interromperam publicação ou exigem atenção à fórmula (ver campo `special` e `warning_message` nos metadados).

## Exemplos

Ler o snapshot mais recente de uma série a partir do diretório de dados brutos:

```python
from pathlib import Path
from bcb_sgs_fetcher import storage

arquivo = storage.latest_series_file(Path("./dados"), series_id=1)
if arquivo is not None:
    linhas = storage.read_series_data(arquivo)
    print(arquivo.name, len(linhas), linhas[-3:])
```

## Referências

- [Portal SGS — Tabelas Estatísticas (BCB)](https://www.bcb.gov.br/estatisticas/tabelaestatistica)
- [Documentação da API de Dados Abertos do BCB](https://dadosabertos.bcb.gov.br/)

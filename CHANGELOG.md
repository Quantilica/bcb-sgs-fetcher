# Changelog

Todas as mudanças notáveis deste projeto serão documentadas neste arquivo.

O formato segue [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/),
e este projeto adere ao [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [0.17.3] - 2027-01-01

### Corrigido

- Aspas curvas, travessões, marcadores e o euro das páginas do SGS saíam como caracteres de controle (U+0080 a U+009F) em nomes, temas, abreviações, descrições e metodologia: as páginas passam a ser lidas como cp1252. Vale para as próximas coletas; os metadados já baixados não mudam. Nomes de arquivo das listagens que tenham esses caracteres também mudam.
- `series metadata ID` falhava com as páginas do SGS (sem charset declarado): `parse_metadata_basic` e `parse_metadata_full` passam a decodificar `bytes`, da mesma forma que o lote.
- `series search` respondia "Nenhum resultado encontrado" mesmo com resultados, porque a página (sem charset declarado) era lida como UTF-8.
- Uma página de metadados que o parser não conseguia ler podia ficar em cache para sempre. Agora todo erro de interpretação tira os dois HTML do cache para a próxima rodada baixar de novo. Eles são movidos para `metadata/.quarentena/` (pasta oculta, que a varredura do bruto ignora), e não mais apagados, porque o erro não distingue página ruim de defeito do parser.

### Alterado

- `bulk.py` foi dividido por assunto em módulos `bulk_*` e `plugin.py` em módulos `plugin_*`. Os dois seguem como fachadas com os mesmos nomes importáveis; comandos, opções, ajuda e códigos de saída não mudam. Quem remenda um nome interno em teste precisa remendar o módulo que o usa.

## [0.17.2] - 2027-01-01

### Alterado

- **O que era cópia local passa a vir do `quantilica-core` (kit do fetcher).** `cli.py` usa `load_host_app`/`standalone_main`. Os testes próprios ficam. Nada muda na saída dos comandos. O piso sobe para `quantilica-core>=0.45.0`.

## [0.17.1] - 2026-12-23

### Corrigido

- Pontos da API com data ou valor inválido deixam de sumir em silêncio: o `fetch_series_data` devolve `SeriesPoints` (uma `list` com o atributo `dropped`), registra um aviso por série com a contagem e exemplos, e o `series sync` informa o total descartado. O que é gravado não muda.
- A caminhada diária por anos não para mais no primeiro ano vazio: encerra só depois de 3 anos vazios (ou 404) seguidos, de modo que um ano sem observações no meio da série não corta o histórico anterior.
- Os clientes HTTP (`SgsDataClient` e `ScraperClient`) passam a obedecer a configuração comum: `QUANTILICA_SSL_VERIFY`/`QUANTILICA_CA_BUNDLE` valem nos dois; o `SgsDataClient` usa o `default_client()` do host (`QUANTILICA_HTTP_ATTEMPTS`, `QUANTILICA_HTTP_RETRY_DELAY`, `QUANTILICA_HTTP_TIMEOUT`; sem a variável, o prazo continua 60 s) e cai num cliente do core com a mesma verificação TLS quando o host não está instalado. O parâmetro `timeout` do `SgsDataClient` passa a aceitar `None` (padrão).

## [0.17.0] - 2026-12-06

### Adicionado

- **Metadados da origem no sidecar.** O sidecar dos arquivos de observações passa a trazer `source_meta` com `last_modified` igual à data da **última observação** e `modified_source="api"` (a API do SGS não manda `Last-Modified`; é a data até onde a série vai, não o instante em que a fonte mudou), mais a URL pedida. Os metadados, o HTML cru e o sidecar regenerado por `metadata_is_done` registram `modified_source="coleta"`, sem data. O conteúdo dos arquivos e o `sha256` não mudam. Novos: `storage.last_observation_date` e `storage.with_source_meta`.

### Corrigido

- `series sync` valida `--period` (`all` ou `latest`) antes de baixar; um valor inválido deixa de estourar dentro de cada worker.
- Elemento obrigatório ausente no HTML do SGS passa a levantar `ValueError` com a descrição do que faltou, em vez de `AttributeError`; resposta da API sem o campo `data` é tratada explicitamente.

### Alterado

- Piso de `quantilica-core` sobe de 0.19.0 para 0.29.0, que traz os campos novos de `SourceMetadata`.
- O CI passa a rodar o pyright como verificação bloqueante.

## [0.16.0] - 2026-11-28

### Adicionado

- `series sync --summary-json ARQUIVO`: grava ao final o resumo da coleta no formato do `sync` do `quantilica-cli` (`schema_version` 1: `total`, `succeeded` (inclui as séries puladas), `failed` e `errors` com o id e a causa de cada série que falhou; `error` com o motivo quando não há catálogo). A opção aparece na ajuda do comando, então o host passa a repassá-la.
- `fetch_data_bulk(failures=...)`: lista opcional que recebe um par `(id da série, causa)` por série que falhou.
- Requer, para os testes, `quantilica-cli>=0.27.0` (módulo `quantilica.cli.summary`).

### Alterado

- `series sync` sem nenhuma série para baixar (catálogo do mês ausente e sem `series_id`/`--ids-file`) sai com código `1` e uma mensagem que diz como gerar o catálogo (`catalogo sync`), em vez de avisar e sair com `0`.
- `catalogo sync`: falha do passo 1 (árvore de grupos) ou do passo 2 (séries desativadas) deixa de ser só um "✗" no resumo com saída `0`. O comando segue com o conjunto incompleto, registra a causa em ERROR e sai com `3` (ou `1` se não houve resultado nenhum, inclusive quando nenhum ID foi extraído). A tolerância a falhas de metadados continua valendo só para o passo 4.
- `series sync`: o fim do comando lista, uma por linha, o id e a causa de cada série que falhou.

### Corrigido

- Série truncada gravada como completa: no percurso diário ano a ano (`get_daily_series`), qualquer `FetchError` ou `ValueError` encerrava o percurso como se fosse o início da série, e a série era gravada só com os anos já lidos. Agora só o HTTP 404 e a lista vazia encerram o percurso; resposta HTTP de erro (403 de firewall de aplicação, 5xx não repetido, página de manutenção), JSON inválido e corpo que não é lista propagam como falha da série.
- Série diária descontinuada: o 404 na consulta inicial (`/ultimos/20`) levantava `HttpStatusError`, ao contrário das séries não diárias e do que a docstring prometia. Agora é "sem dados" (WARNING com o id, devolve `[]`), então a série não conta como falha em toda rodada; os demais erros nessa consulta propagam.
- `fetch_series_data` (séries não diárias e `period="latest"`) devolvia lista vazia para qualquer erro, confundindo falha com "sem dados". Agora só o HTTP 404 devolve `[]` (com aviso em WARNING); os demais erros propagam.
- `fetch_data_bulk`: com o erro propagando, a série que falha conta como falha (nunca como "skipped"), nada é gravado para ela e a linha de ERROR traz o id, a classe da exceção e a causa.

## [0.15.0] - 2026-11-19

### Alterado
- CI e infraestrutura alinhados ao template (fetcher-template v0.2.1).
- `catalogo sync`: o handshake com o portal (`init_session`, que também roda em cada renovação de sessão) passa a tentar 6 rodadas com espera de 15 s a 240 s em erro 5xx ou de transporte, além das tentativas rápidas da camada HTTP; erro 4xx continua falhando de imediato.
- `catalogo sync --skip-existing` considera a série pronta quando o JSON combinado existe e é válido ou quando só resta o sidecar `.manifest.json` (o arquivo de dados pode já ter sido removido depois de guardado em outro lugar). Um JSON válido sem sidecar (rodada morta entre as duas gravações) recebe o sidecar de volta; um JSON truncado é removido e a série é baixada de novo.
- `catalogo sync` encerra com código `3` (sucesso parcial) quando é interrompido por SIGTERM ou por `--max-runtime` depois de baixar ao menos uma série, e com `1` se nada novo foi baixado. Sem interrupção o código de saída não muda.

### Adicionado
- Testes: identidade do registro conferida.
- `catalogo sync --max-runtime SEGUNDOS`: ao esgotar o tempo, o passo 4 para de iniciar séries, deixa as em andamento terminarem e sai com `3`; uma nova rodada com `--skip-existing` continua de onde parou (no mesmo mês, pois o diretório de dados é particionado por mês).
- `fetch_metadata_bulk(stop_event=...)` e `metadata_is_done()`: parada cooperativa dos workers e critério único de "série já baixada".

### Corrigido
- `catalogo sync`: quando a renovação da sessão falha (por exemplo, o portal responde 5xx no `index.jsp` logo depois de um erro 500 em `cmiMetadados.jsp`), a série conta como falha e o worker segue, em vez de a exceção derrubar o pipeline inteiro. Antes da próxima série o worker espera (30 s, dobrando a cada falha seguida, no máximo 300 s) e tenta renovar de novo, para não sobrecarregar o portal. A falha ao abrir a sessão de um worker recebe o mesmo tratamento, e a falha da sessão inicial do passo 4 vira mensagem clara com saída `1`.
- SIGTERM durante o passo 4 do `catalogo sync` passa a ser tratado: os workers terminam a série em andamento e a execução sai de forma ordenada. As gravações já eram atômicas, então nenhuma interrupção deixa JSON ou HTML parcial que o `--skip-existing` tomaria por pronto.
- CI: o `uv sync` do workflow de testes deixa de passar `--index` e `--index-strategy` do índice Quantilica. O pacote não depende de nada que só exista no índice, e o GitHub Pages responde com 503 intermitente quando o caminho não existe, o que derrubava o job.

## [0.14.0] - 2026-11-14

### Alterado
- `FetcherInfo.licenca` passa a declarar a licença da fonte: ODbL (evidência: https://dadosabertos.bcb.gov.br/dataset/11-taxa-de-juros---selic).

## [0.13.0] - 2026-11-11

### Adicionado
- O fetcher declara os fatos da fonte (`FetcherInfo`: id canônico, apelidos, órgão, licença, página e cadência) para o registro de fetchers da Quantilica.

### Alterado
- Requer `quantilica-core>=0.19.0` (e `quantilica-cli>=0.17.0` como host).

### Corrigido
- `series sync` não sai mais com código 0 quando alguma série falha: sai com `3` se parte das séries baixou e parte falhou, com `1` se nenhuma baixou e com `0` sem falhas, o mesmo contrato do `sync` dos demais fetchers. Série pulada (`--skip-existing`, ou sem dados) conta como sucesso. `catalogo sync` (coleta do catálogo) continua tolerando falhas de metadados e saindo com `0`.

## [0.12.0] - 2026-11-05

### Adicionado
- `DataRepository.path_for_entry`: caminho de destino de uma série no layout de snapshots (`data/series_<id>@<AAAAMMDDTHHMMSS>.json`).
- Download de séries desativadas com disjuntor: após 3 falhas consecutivas de scraping ou de resposta inválida, o download é encerrado com aviso, em vez de insistir em todas as séries restantes.

### Alterado
- Exige `quantilica-core>=0.16.0` (antes `>=0.8.1`), que traz `path_for_entry` e `FreshnessPolicy`.
- O plugin declara a política de frescor `REMOTE_ONLY`: a API JSON não tem validadores HEAD/ETag confiáveis, então a frescura é decidida pelo conteúdo, sem sondagem remota.

## [0.11.0] - 2026-10-20

### Adicionado
- `ScraperClient.renew()`: reset completo de sessão (fecha o cliente, limpa cookies e refaz o handshake `/index.jsp`).
- `validate_metadata_iframe()`: valida os iframes de metadados (`cmiDadosBasicos`/`cmiMetadados`) antes de persistir — rejeita página vazia, de sessão expirada ou sem o marcador estrutural ("Dados básicos da série") via `SessionExpiredError`.
- `ScraperClient(shared_limiter=...)`: permite compartilhar um `RateLimiter` entre workers.
- Escrita de manifest sidecars (`.manifest.json`) para os HTMLs crus de metadados (`{id:06d}_basic.html` / `{id:06d}_full.html`) via novo `storage.save_bytes_with_manifest`, tornando-os visíveis a quem lista os arquivos pelo manifest.

### Corrigido
- **Sessão SGS ("Sessão expirada" em todo POST):** o `ScraperClient` agora mantém um cliente HTTP **persistente** (`_ensure_client`), preservando os `Set-Cookie` (`JSESSIONID`, `TS`, `SGS`) que o `/index.jsp` envia no redirect 302. Antes, o cliente transitório descartava esses cookies e todo POST a `localizarSeries.do` era tratado como sessão expirada.
- **Validação dos iframes de metadados:** `request_metadata_html` passa a rodar `validate_metadata_iframe` em cada GET, levantando `SessionExpiredError` (que aciona o retry de sessão) em vez de salvar a página de erro e só falhar no parse.
- **Layout do metadado combinado no `catalogo sync`:** o `{id:06d}.json` passa a ser escrito ao lado dos HTMLs em `bcb-sgs_{YYYY-MM}/metadata/` (`storage.write_combined_metadata`), em vez do caminho aninhado incorreto `metadata/bcb-sgs_{YYYY-MM}/metadata/` que nenhum consumidor encontrava.
- **`Series ID mismatch` (off-by-N):** quando a SGS devolve metadados de uma série diferente da solicitada, o erro agora é retentável (`bulk.SeriesMismatchError`) — renova a sessão e refaz a requisição — em vez de descartar a série definitivamente.
- Remoção de sidecars junto ao descarte de HTML inválido (`_unlink_artifact`), evitando sidecars órfãos no disco.
- Padronização de `source_id='bcb-sgs'` nos manifests de armazenamento.

### Alterado
- **Pacing global:** `fetch_metadata_bulk` usa um único `RateLimiter` compartilhado por todos os workers (cadência global, não por cliente), preservando a taxa agregada histórica (`intervalo do worker ÷ nº de workers`), com **backoff** automático na primeira expiração de sessão (freio anti-WAF).
- Renovação de sessão no worker passa a usar `renew()` (recria o cliente) em vez de re-bater em `/index.jsp`.
- Consolidação de `cli.py` em thin wrapper canônico delegando para o plugin Typer/Rich (redução de 515 para 24 LOC).
- Saneamento de pacing: substituição de 11 chamadas imperativas a `time.sleep` em `bulk.py` por taxa de cadência centralizada via `HttpClient(min_interval=...)`.

## [0.9.2] - 2026-10-02
### Adicionado
- Escrita de manifest sidecars (`.manifest.json`) em `storage.write_series_data` e `storage.write_metadata` utilizando `write_manifest_sidecar` e `DownloadManifest` de `quantilica-core>=0.8.1`, garantindo rastreabilidade de proveniência com SHA-256 para todas as séries e metadados baixados.
### Alterado
- Dependência `quantilica-core` elevada para `>=0.8.1`.

## [0.9.1] - 2026-10-02
### Corrigido
- Renovação transparente de sessão HTTP (`JSESSIONID`) no `ScraperClient` (`fetch_validated`) com detecção de redirecionamento, status 401/403/419/440 e marcadores de sessão expirada do SGS, com retries automáticos.
- Headers HTTP atualizados com User-Agent de navegador moderno, `Accept`, `Referer` e `Accept-Language: pt-BR` seguro contra HTTP 406.
- Validação de conteúdo HTML antes de persistir em cache em `bulk.py` (`_parse_validated_html`), descartando respostas inválidas e expurgando cache corrompido.
- Extração resiliente de IDs em `extract_ids_from_data_dir` com fallback linha a linha e mensagens diagnósticas detalhadas no Passo 3/4 do `catalogo sync`.
- Correção de bugs latentes no `ScraperClient` (`scraper.session` inexistente em `fetch_metadata_bulk` e `_transport` em `get_scraper`).

## [0.9.0] - 2026-08-30
### Alterado
- Migração de `httpx` para `httpx2` (fork mantido pelo Pydantic, API idêntica) em `ScraperClient`, `data.py` e testes; `ScraperClient` agora aceita transportes `httpx2`.
- Dependência `quantilica-core` elevada para `>=0.6.0` (versão que migra para `httpx2`).

## [0.8.1] - 2026-08-10
### Corrigido
- Atualizada dependência `quantilica-core` para `>=0.5.0` devido à exigência do parâmetro `data` no `HttpClient.request`.

## [0.8.0] - 2026-08-10
### Alterado
- Migração completa da CLI para utilização da SDK unificada (`BcbSgsFetcherApp` estendendo `FetcherApp`).
- Remoção do encapsulamento `ScraperClient` proprietário em favor do `HttpClient` do `quantilica-core`.
### Removido
- Removido `DEFAULT_OUTPUT_DIR` disperso em arquivo genérico `constants.py`.

## [0.7.0] - 2026-08-07
### Alterado
- Refatoração arquitetural: Remoção de dependências (`quantilica-cli` e `quantilica-catalog`) e limpeza de imports. Os fetchers agora são pacotes de extração puros, dependendo estritamente do `quantilica-core`.

## [0.5.0] - 2026-07-18

### Corrigido

- **`series search` (CLI standalone) quebrava com `AttributeError`** — `cli.py` usava
  `row.series_name`, campo inexistente em `GrupoSeriesRow` (o correto é `name_index`).
- Exemplo do README usava `basic.frequency_acronym` (inexistente em
  `SeriesMetadataBasic`) — corrigido para `basic.frequency`.

### Alterado

- Dependência de `quantilica-core` trocada de `git+https://...` para
  `quantilica-core>=0.3.1` (versão publicada no PyPI). `typer`/`rich` (usados pelo
  `plugin.py`) são fornecidos pelo host `quantilica-cli`, não declarados pelo fetcher.
- `httpx>=0.28.1` agora declarado diretamente (é importado em `data.py`/`scraper.py`;
  antes chegava só transitivamente).
- Removido `[tool.hatch.metadata] allow-direct-references` (não há mais dep git).

### Adicionado

- `py.typed` (marcador de pacote tipado) + classifier `Typing :: Typed`.
- Metadados PEP 639 de licença (`license = "MIT"` + `license-files`).
- Configuração de `ruff` (`E/F/I/UP/B`) e `pytest`.
- Workflows de CI (teste com `uv` + `ruff` + `pytest`) e de publicação via
  Trusted Publishing (OIDC).

# MdSuite API

Uma API em Python que entende e manipula as pastas de Markdown dos apps da MdSuite
(**MdBible, MdCalendar, MdHabits, MdMoney, MdPrayer**) **no mesmo formato que os apps**: o que a API
escreve, o app lê; o que o app escreve, a API lê. Zero dependências (só biblioteca padrão, Python ≥ 3.8).

## Instalação (comando `mdsuite`)

```powershell
.\install.ps1          # Windows (usa pipx se existir, senão pip --user e ajusta o PATH)
./install.sh           # Linux/macOS
```

Depois, em qualquer terminal: `mdsuite` (equivale a `mdsuite serve`) aceita os mesmos argumentos
(`--port 9000`, `--token …`, `--bible PASTA`, …). Na **primeira execução** ele pergunta a pasta de cada
app e grava em `%APPDATA%\mdsuite\config.json` (`~/.config/mdsuite/config.json` fora do Windows;
sobrescreva com `MDSUITE_CONFIG`). Argumentos e variáveis de ambiente têm precedência sobre o arquivo.
`mdsuite config` reconfigura as pastas; `mdsuite config --show` mostra o que está salvo.
Desinstalar: `.\install.ps1 -Uninstall` / `./install.sh --uninstall`.

## Uso

```powershell
mdsuite serve `
  --bible    C:\Vault\MdBible `
  --calendar C:\Vault\MdCalendar `
  --habits   C:\Vault\MdHabits `
  --money    C:\Vault\MdMoney `
  --prayer   C:\Vault\Prayer
```

Só os apps configurados ficam ativos (também por `--config arquivo.json` ou variáveis `MDBIBLE_VAULT`,
`MDCALENDAR_VAULT`, …). Escuta em `127.0.0.1:8765`; fora de localhost exige `--token` (Bearer).
`GET /api` lista todas as rotas. Como biblioteca:

```python
from mdsuite_api.prayer import PrayerStore
PrayerStore("C:/Vault/Prayer").today()
```

## O que cada app expõe

| App | Funções principais |
|---|---|
| **MdBible** | traduções e livros; ler capítulo/passagem (`João 3.16-18`, `jhn 3:16`); comparar versões; busca; copiar versículo (callout/texto); marginália e cores de destaque; notas (CRUD, tags, pastas, "citam este versículo"); caderno do capítulo; planos de leitura (criar `4/day` ou `by AAAA-MM-DD`, marcar dia, leitura parcial `read::`); settings |
| **MdCalendar** | eventos CRUD por período/categoria/busca, dia inteiro, importar `.ics` |
| **MdHabits** | tarefas (ADHOC/DAILY/WEEKLY/DAYS_OF_WEEK/MONTHLY/HABIT), valores, penalidades, recompensas, tema anual + objetivos; completar/desfazer; **pontos derivados do ledger**; resgatar recompensa, aplicar penalidade, ajustes; semanas (instâncias, ledger, saúde, revisão) |
| **MdMoney** | contas, categorias, itens anuais (12 meses + `*-paid`), lançamentos em *ledger* (`<ano> <Mon> - <grupo>.md`), saldo, resumo mensal, relatório por categoria, saldo inicial, importação de linhas de extrato com `match:` e sem duplicar |
| **MdPrayer** | itens (tópico/declaração/pedido), responder (com veredito), atualizações, "feito", reabrir, ordem, "orar hoje", log mensal, settings |

## Fidelidade de formato

- Chaves de frontmatter desconhecidas e prosa são preservadas ao reescrever (`Doc` em `common.py`).
- Escritas atômicas (arquivo temporário + `os.replace`), como os apps.
- Cada app mantém seu estilo: MdHabits grava valores como JSON-literal; MdCalendar sem linha em branco após
  o `---`; MdPrayer com slugs e `days: [sun, mon]`; MdMoney com valores `12.5` (sem zeros) e wikilinks entre aspas.
- Leitura tolerante, igual aos apps: notas ilegíveis são ignoradas, nunca fatais (`fev` legado, versículos
  `1.`/`1)`/`**1**`, âncoras `^gen-1-1`, `jr 37(1).md` ignorado, cópias `.sync-conflict-` ignoradas).

## Limites conhecidos (deliberados)

- MdBible: o texto bíblico é somente leitura (como no app); não move pastas nem instala versões/zip; não
  migra campos antigos (`highlight:` em notas, `[^psa-1-3]`).
- MdHabits: não "fecha" semanas nem penaliza hábitos perdidos (o app faz isso ao abrir; ele reconcilia ao
  carregar). Semana fechada é somente leitura.
- MdMoney: não lê PDF de extrato (só linhas já extraídas); não aprende padrões `match:`; transferências
  entre contas (`transfer:`) são lidas mas não criadas.
- MdCalendar: formato antigo de bullets (≤ 0.4.0) e `RRULE`/`EXDATE` do `.ics` não são suportados.
- Escritas são serializadas por um lock, mas o app aberto sobre a mesma pasta continua sendo outro escritor:
  evite editar a mesma nota nos dois ao mesmo tempo (o sync do app detecta mudanças externas).

## Testes

```powershell
python -m unittest discover -s tests
```

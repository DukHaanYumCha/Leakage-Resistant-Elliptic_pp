#!/usr/bin/env python
"""Leakage-resistant address features for any list of Bitcoin addresses.

Computes the 55 address-level features of Elliptic++ for the addresses in a CSV file, using only the transactions of each
address up to a cap block. The feature definitions are those of notebook 02.

    python leakage_resistant_features.py --addresses my_addresses.csv --cutoff-block 457734 --out features.parquet

Input
    A CSV file with a column `address`. An optional column `cap_block` gives a cap per address. Other columns, for
    example a label, are copied to the output.

Cap
    An address uses its own `cap_block` if the file gives one, otherwise `--cutoff-block`. Without either, all its
    transactions in the scope are used (lifetime features).

Scope
    ledger    all transactions of the address in the ledger (default). `num_timesteps_appeared_in` counts periods of
              `--step-length` blocks, by default 2,016, close to the distance between two Elliptic time steps.
    elliptic  only the transactions of the Elliptic dataset, as in the paper. Time steps are those of Elliptic.

Further restrictions, which combine with either scope
    --first-block N       ignores transactions before block N, so that features describe the activity of an address
                          in the block range from N to its cap.
    --transactions FILE   a CSV file with a column `tx_hash`. Only these transactions are used, for example the
                          transactions sampled by another dataset.

Needs the Parquet files written by notebook 00 (the ledger) in `--data`, and for the scope `elliptic` also those of
notebook 01. Addresses that are not in the ledger, or have no transaction up to their cap, get no features and are
listed in a second file next to the output.
"""
import argparse
import os
from pathlib import Path

import duckdb
import pandas as pd

STATS = ['total', 'min', 'max', 'mean', 'median']
FEATURES = (
    [f'btc_{q}_{s}' for q in ['transacted', 'sent', 'received'] for s in STATS]
    + [f'fees_{s}' for s in STATS] + [f'fees_as_share_{s}' for s in STATS]
    + [f'blocks_btwn_{q}_{s}' for q in ['txs', 'input_txs', 'output_txs'] for s in STATS]
    + [f'transacted_w_address_{s}' for s in STATS] + ['num_addr_transacted_multiple']
    + ['total_txs', 'num_txs_as_sender', 'num_txs_as receiver']
    + ['first_block_appeared_in', 'last_block_appeared_in', 'lifetime_in_blocks',
       'first_sent_block', 'first_received_block', 'num_timesteps_appeared_in'])
assert len(FEATURES) == 55


def stat_block(col, prefix):
    return ', '.join(f'{fn}({col}) AS {prefix}_{s}' for fn, s in zip(['SUM', 'MIN', 'MAX', 'AVG', 'MEDIAN'], STATS))


def aggregate(con, rows):
    """The aggregation of notebook 02, for the addresses in the table `egos` and the transactions in the view `rows`."""
    gaps = {}
    for name, cond in [('txs', 'TRUE'), ('input_txs', 'net_sent > 0'), ('output_txs', 'net_received > 0')]:
        gaps[name] = f"""
            SELECT addrID, {stat_block('g', f'blocks_btwn_{name}')}
            FROM (SELECT addrID, blockID - LAG(blockID) OVER (PARTITION BY addrID ORDER BY blockID) AS g
                  FROM {rows} WHERE {cond})
            WHERE g IS NOT NULL GROUP BY addrID"""
    query = f"""
    WITH base AS (
        SELECT addrID,
               {stat_block('transacted', 'btc_transacted')},
               {stat_block('net_sent', 'btc_sent')},
               {stat_block('net_received', 'btc_received')},
               {stat_block('tx_fee', 'fees')},
               {stat_block('fee_share', 'fees_as_share')},
               COUNT(*) AS total_txs,
               SUM(CASE WHEN net_sent > 0 THEN 1 ELSE 0 END) AS num_txs_as_sender,
               SUM(CASE WHEN net_received > 0 THEN 1 ELSE 0 END) AS "num_txs_as receiver",
               MIN(blockID) AS first_block_appeared_in,
               MAX(blockID) AS last_block_appeared_in,
               MAX(blockID) - MIN(blockID) AS lifetime_in_blocks,
               COALESCE(MIN(CASE WHEN net_sent > 0 THEN blockID END), 0) AS first_sent_block,
               COALESCE(MIN(CASE WHEN net_received > 0 THEN blockID END), 0) AS first_received_block
        FROM {rows} GROUP BY addrID),
    g_all AS ({gaps['txs']}), g_in AS ({gaps['input_txs']}), g_out AS ({gaps['output_txs']}),
    nsteps AS (
        SELECT d.addrID, COUNT(DISTINCT s.time_step) AS num_timesteps_appeared_in
        FROM (SELECT DISTINCT addrID, blockID FROM {rows}) d
        JOIN steps s ON d.blockID BETWEEN s.first_block AND s.last_block
        GROUP BY d.addrID),
    sides AS (
        SELECT addrID AS ego, txID,
               MAX(CASE WHEN net_sent > 0 THEN 1 ELSE 0 END) AS sends,
               MAX(CASE WHEN net_received > 0 THEN 1 ELSE 0 END) AS receives
        FROM {rows} GROUP BY addrID, txID),
    pairs AS (
        SELECT s.ego, s.txID, o.addrID AS cp
        FROM sides s JOIN (SELECT DISTINCT txID, addrID FROM tout) o USING (txID)
        WHERE s.sends = 1 AND o.addrID <> s.ego
        UNION
        SELECT s.ego, s.txID, i.addrID AS cp
        FROM sides s JOIN (SELECT DISTINCT txID, addrID FROM ti) i USING (txID)
        WHERE s.receives = 1 AND i.addrID <> s.ego),
    cp AS (
        SELECT ego AS addrID, {stat_block('n', 'transacted_w_address')},
               SUM(CASE WHEN n > 1 THEN 1 ELSE 0 END) AS num_addr_transacted_multiple
        FROM (SELECT ego, cp, COUNT(DISTINCT txID) AS n FROM pairs GROUP BY ego, cp) GROUP BY ego)
    SELECT e.address, e.addrID, e.cap_block, base.* EXCLUDE (addrID),
           g_all.* EXCLUDE (addrID), g_in.* EXCLUDE (addrID), g_out.* EXCLUDE (addrID),
           nsteps.num_timesteps_appeared_in, cp.* EXCLUDE (addrID)
    FROM egos e
    JOIN base USING (addrID)
    LEFT JOIN g_all USING (addrID) LEFT JOIN g_in USING (addrID) LEFT JOIN g_out USING (addrID)
    LEFT JOIN nsteps USING (addrID) LEFT JOIN cp USING (addrID)
    ORDER BY e.address"""
    df = con.execute(query).fetchdf()
    df[FEATURES] = df[FEATURES].fillna(0)
    return df[['address', 'addrID', 'cap_block'] + FEATURES]


def compute(addresses, data, scope='ledger', cutoff_block=None, step_length=2016, threads=None, memory_limit=None,
            verbose=True, first_block=None, transactions=None):
    """Returns (features, missing) for a data frame `addresses` with a column `address` and optionally `cap_block`."""
    data = Path(data)
    say = print if verbose else (lambda *a, **k: None)
    con = duckdb.connect()
    con.execute(f'PRAGMA threads={threads or os.cpu_count()}')
    if memory_limit:
        con.execute(f"PRAGMA memory_limit='{memory_limit}'")
    con.execute(f"PRAGMA temp_directory='{data / 'duckdb_tmp'}'")
    k = {name: data / f'kondor_{name}.parquet' for name in ['addresses', 'tx', 'txin', 'txout']}

    given = addresses.copy()
    given['address'] = given.address.astype(str).str.strip()
    given = given.drop_duplicates('address').reset_index(drop=True)
    if 'cap_block' not in given:
        given['cap_block'] = pd.NA
    last_block = con.execute(f"SELECT MAX(blockID) FROM '{k['tx']}'").fetchall()[0][0]
    default_cap = last_block if cutoff_block is None else cutoff_block
    given['cap_block'] = pd.to_numeric(given.cap_block, errors='coerce').fillna(default_cap).astype('int64')
    say(f'{len(given):,} addresses, ledger up to block {last_block:,}, scope {scope}')

    con.register('given', given[['address', 'cap_block']])
    con.execute(f"""
        CREATE OR REPLACE TABLE egos AS
        SELECT g.address, a.addrID, g.cap_block
        FROM given g JOIN '{k['addresses']}' a ON a.address = g.address""")
    n_found = con.execute('SELECT COUNT(*) FROM egos').fetchall()[0][0]
    say(f'{n_found:,} found in the ledger')
    max_cap = con.execute('SELECT COALESCE(MAX(cap_block), 0) FROM egos').fetchall()[0][0]

    # transactions in the scope that involve one of the addresses, up to the largest cap
    scope_filter = ''
    if scope == 'elliptic':
        scope_filter = f"AND t.txID IN (SELECT kondor_txID FROM '{data / 'elliptic_tx.parquet'}')"
    elif scope != 'ledger':
        raise ValueError("scope must be 'ledger' or 'elliptic'")
    if first_block is not None:
        scope_filter += f" AND t.blockID >= {int(first_block)}"
    if transactions is not None:
        hashes = pd.DataFrame({'tx_hash': transactions.tx_hash.astype(str).str.strip().str.lower().unique()})
        con.register('given_txs', hashes)
        con.execute(f"""CREATE OR REPLACE TABLE listed AS
                        SELECT h.txID FROM '{data / 'kondor_txh.parquet'}' h
                        JOIN given_txs g ON LOWER(h.tx_hash) = g.tx_hash""")
        n_listed = con.execute('SELECT COUNT(*) FROM listed').fetchall()[0][0]
        say(f'{n_listed:,} of {len(hashes):,} listed transactions found in the ledger')
        scope_filter += " AND t.txID IN (SELECT txID FROM listed)"
    con.execute(f"""
        CREATE OR REPLACE TABLE etx AS
        SELECT t.txID, t.blockID
        FROM '{k['tx']}' t
        WHERE t.blockID <= {max_cap} {scope_filter}
          AND t.txID IN (SELECT txID FROM '{k['txin']}'  WHERE addrID IN (SELECT addrID FROM egos)
                         UNION
                         SELECT txID FROM '{k['txout']}' WHERE addrID IN (SELECT addrID FROM egos));
        CREATE OR REPLACE TABLE ti AS
            SELECT txID, addrID, sum AS sats FROM '{k['txin']}' WHERE txID IN (SELECT txID FROM etx);
        CREATE OR REPLACE TABLE tout AS
            SELECT txID, addrID, sum AS sats FROM '{k['txout']}' WHERE txID IN (SELECT txID FROM etx);
        CREATE OR REPLACE TABLE tx_totals AS
            SELECT t.txID, t.blockID,
                   COALESCE(i.s, 0) / 1e8 AS tx_in,
                   COALESCE(o.s, 0) / 1e8 AS tx_out,
                   GREATEST(COALESCE(i.s, 0) - COALESCE(o.s, 0), 0) / 1e8 AS tx_fee
            FROM etx t
            LEFT JOIN (SELECT txID, SUM(sats) AS s FROM ti   GROUP BY txID) i USING (txID)
            LEFT JOIN (SELECT txID, SUM(sats) AS s FROM tout GROUP BY txID) o USING (txID);""")
    say(f"{con.execute('SELECT COUNT(*) FROM etx').fetchall()[0][0]:,} transactions")

    if scope == 'elliptic':
        con.execute(f"""CREATE OR REPLACE TABLE steps AS
                        SELECT time_step, first_block, last_block FROM '{data / 'timestep_blocks.parquet'}'""")
    else:
        con.execute(f"""CREATE OR REPLACE TABLE steps AS
                        SELECT i AS time_step, i * {step_length} AS first_block, (i + 1) * {step_length} - 1 AS last_block
                        FROM range(0, {last_block // step_length + 1}) r(i)""")

    con.execute("""
        CREATE OR REPLACE TABLE per_tx AS
        WITH ein AS (
            SELECT addrID, txID, SUM(sats) / 1e8 AS ego_in FROM ti
            WHERE addrID IN (SELECT addrID FROM egos) GROUP BY addrID, txID),
        eout AS (
            SELECT addrID, txID, SUM(sats) / 1e8 AS ego_out FROM tout
            WHERE addrID IN (SELECT addrID FROM egos) GROUP BY addrID, txID),
        stake AS (
            SELECT COALESCE(ein.addrID, eout.addrID) AS addrID,
                   COALESCE(ein.txID, eout.txID) AS txID,
                   COALESCE(ein.ego_in, 0) AS ego_in,
                   COALESCE(eout.ego_out, 0) AS ego_out
            FROM ein FULL OUTER JOIN eout ON ein.addrID = eout.addrID AND ein.txID = eout.txID)
        SELECT s.addrID, s.txID, t.blockID,
               GREATEST(s.ego_in - s.ego_out, 0) AS net_sent,
               GREATEST(s.ego_out - s.ego_in, 0) AS net_received,
               ABS(s.ego_in - s.ego_out) AS transacted,
               t.tx_fee,
               CASE WHEN t.tx_in > 0 THEN t.tx_fee * GREATEST(s.ego_in, s.ego_out) / t.tx_in ELSE 0 END AS fee_share
        FROM stake s JOIN tx_totals t USING (txID);
        CREATE OR REPLACE VIEW rows_capped AS
        SELECT p.* FROM per_tx p JOIN egos e USING (addrID) WHERE p.blockID <= e.cap_block""")

    features = aggregate(con, 'rows_capped')
    extra = [c for c in given.columns if c not in ('address', 'cap_block')]
    if extra:
        features = features.merge(given[['address'] + extra], on='address', how='left')
        features = features[['address', 'addrID', 'cap_block'] + extra + FEATURES]

    found = set(con.execute('SELECT address FROM egos').fetchdf().address)
    missing = given[~given.address.isin(set(features.address))][['address', 'cap_block']].copy()
    missing['reason'] = ['no transaction up to the cap' if a in found else 'not in the ledger' for a in missing.address]
    say(f'{len(features):,} addresses with features, {len(missing):,} without')
    return features, missing


def main():
    here = Path(__file__).resolve().parent
    if not (here / 'data').exists() and (here.parent / 'data').exists():
        here = here.parent          # the script sits in a subfolder such as notebooks/
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--addresses', required=True, help='CSV file with a column `address`, optionally `cap_block`')
    p.add_argument('--out', required=True, help='output file, .parquet or .csv')
    p.add_argument('--cutoff-block', type=int, default=None, help='cap for addresses without their own cap_block')
    p.add_argument('--scope', choices=['ledger', 'elliptic'], default='ledger')
    p.add_argument('--first-block', type=int, default=None, help='ignore transactions before this block')
    p.add_argument('--transactions', default=None, help='CSV file with a column `tx_hash`, use only these transactions')
    p.add_argument('--step-length', type=int, default=2016, help='blocks per time step for the scope `ledger`')
    p.add_argument('--data', default=str(here / 'data' / 'processed'), help='folder with the Parquet files of notebook 00')
    p.add_argument('--threads', type=int, default=None)
    p.add_argument('--memory-limit', default=None, help="for example '320GB'")
    a = p.parse_args()

    transactions = pd.read_csv(a.transactions) if a.transactions else None
    features, missing = compute(pd.read_csv(a.addresses), a.data, a.scope, a.cutoff_block, a.step_length,
                                a.threads, a.memory_limit, first_block=a.first_block, transactions=transactions)
    out = Path(a.out)
    if out.suffix == '.csv':
        features.to_csv(out, index=False)
    else:
        features.to_parquet(out, index=False)
    missing_file = out.with_name(out.stem + '_missing.csv')
    missing.to_csv(missing_file, index=False)
    print(f'written {out} and {missing_file}')


if __name__ == '__main__':
    main()

// An agent pays for one Boneyard backtest with Solana Pay and runs its rule.
//
//   node agent/pay-and-run.mjs <rule.json> --keypair <payer.json> [--cluster devnet|mainnet] [--runner URL] [--rpc URL] [--cost 0.03] [--pay-only]
//
// It asks the runner for a quote, sends the quoted SOL to the recipient in a transfer that lists the quote's reference
// key, waits for confirmation, then posts the rule with that reference. The keypair file stays on the agent's machine.
import { readFileSync } from 'node:fs'
import {
  AccountRole,
  address,
  appendTransactionMessageInstruction,
  createKeyPairSignerFromBytes,
  createSolanaRpc,
  createTransactionMessage,
  getBase64EncodedWireTransaction,
  getSignatureFromTransaction,
  pipe,
  setTransactionMessageFeePayerSigner,
  setTransactionMessageLifetimeUsingBlockhash,
  signTransactionMessageWithSigners,
} from '@solana/kit'

const args = process.argv.slice(2)
const opt = (name, dflt) => (args.includes(name) ? args[args.indexOf(name) + 1] : dflt)
const rulePath = args[0]
const runner = opt('--runner', 'https://62-238-12-15.sslip.io/boneyard')
const cluster = opt('--cluster', 'devnet')
const rpcUrl = opt('--rpc', cluster === 'mainnet' ? 'https://api.mainnet-beta.solana.com' : 'https://api.devnet.solana.com')
const cost = Number(opt('--cost', '0.03'))
if (!rulePath || !opt('--keypair')) {
  console.error('usage: node agent/pay-and-run.mjs <rule.json> --keypair <payer.json> [--runner URL] [--rpc URL]')
  process.exit(2)
}

const post = async (path, body) => {
  const r = await fetch(runner + path, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
  return { status: r.status, body: await r.json() }
}

const payer = await createKeyPairSignerFromBytes(new Uint8Array(JSON.parse(readFileSync(opt('--keypair'), 'utf8'))))
const rpc = createSolanaRpc(rpcUrl)
const quote = (await post('/v1/quote', { cluster })).body
if (!quote.reference) throw new Error(`no quote: ${JSON.stringify(quote)}`)
if (quote.cluster !== cluster) throw new Error(`asked for a ${cluster} quote and got ${quote.cluster}`)
console.log(`quote: ${quote.lamports / 1e9} SOL to ${quote.recipient} on ${quote.cluster}, reference ${quote.reference}`)

// System program transfer (instruction 2, lamports as u64), with the reference as an extra read-only account.
const data = new Uint8Array(12)
const view = new DataView(data.buffer)
view.setUint32(0, 2, true)
view.setBigUint64(4, BigInt(quote.lamports), true)
const transfer = {
  programAddress: address('11111111111111111111111111111111'),
  accounts: [
    { address: payer.address, role: AccountRole.WRITABLE_SIGNER, signer: payer },
    { address: address(quote.recipient), role: AccountRole.WRITABLE },
    { address: address(quote.reference), role: AccountRole.READONLY },
  ],
  data,
}
const { value: blockhash } = await rpc.getLatestBlockhash().send()
const tx = await signTransactionMessageWithSigners(
  pipe(
    createTransactionMessage({ version: 0 }),
    (m) => setTransactionMessageFeePayerSigner(payer, m),
    (m) => setTransactionMessageLifetimeUsingBlockhash(blockhash, m),
    (m) => appendTransactionMessageInstruction(transfer, m),
  ),
)
const signature = getSignatureFromTransaction(tx)
await rpc.sendTransaction(getBase64EncodedWireTransaction(tx), { encoding: 'base64' }).send()
console.log(`paid: ${signature}`)
for (let i = 0; i < 30; i++) {
  const { value } = await rpc.getSignatureStatuses([signature]).send()
  const s = value[0]
  if (s?.err) throw new Error(`payment failed: ${JSON.stringify(s.err)}`)
  if (s && (s.confirmationStatus === 'confirmed' || s.confirmationStatus === 'finalized')) break
  await new Promise((r) => setTimeout(r, 1000))
}

if (args.includes('--pay-only')) {
  // Paid and not run: the reference stays good for a week; send it with the rule to /v1/run.
  console.log(`reference: ${quote.reference}`)
  process.exit(0)
}
const rule = JSON.parse(readFileSync(rulePath, 'utf8'))
// The money has moved: keep asking with the same reference while the runner has not yet seen the payment or cannot reach
// the cluster. Any other refusal is final and printed with the reference, so the payment can be traced.
let res
for (let i = 0; i < 12; i++) {
  res = await post('/v1/run', { rule, cost, cluster, reference: quote.reference })
  const wait = res.status === 402 && /no confirmed payment|could not reach/.test(res.body.error)
  if (!(wait || res.status === 500)) break
  await new Promise((r) => setTimeout(r, 5000))
}
if (res.status !== 200) throw new Error(`run refused (${res.status}): ${res.body.error}; reference ${quote.reference}, payment ${signature}`)
const pct = (v) => `${v >= 0 ? '+' : ''}${(100 * v).toFixed(1)}%`
for (const [label, s] of [['every pool that existed', res.body.every_pool], ['only pools alive today', res.body.survivors]]) {
  console.log(s.trades ? `${label}: ${s.trades} trades, median ${pct(s.median)}, mean ${pct(s.mean)}` : `${label}: no trades`)
}
const g = res.body.gap?.median_gap_ci
if (g) console.log(`median gap, survivors minus every pool: ${pct(g[0])} to ${pct(g[1])}`)

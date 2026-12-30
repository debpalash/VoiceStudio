// Throwaway: a proxy that closes every tunnel after a fixed number of received bytes.
import { createServer } from 'node:http';
import { connect } from 'node:net';
const limit = Number(process.env.CUT_BYTES);
let cuts = 0, tunnels = 0, total = 0;
const hosts = new Map();
const server = createServer((_req, res) => { res.statusCode = 501; res.end(); });
server.on('connect', (req, client, head) => {
  const [host, port] = req.url.split(':');
  tunnels++;
  const up = connect(Number(port), host, () => { client.write('HTTP/1.1 200 OK\r\n\r\n'); up.write(head); client.pipe(up); });
  let got = 0;
  up.on('data', (d) => {
    got += d.length; total += d.length;
    if (got > limit) { cuts++; hosts.set(host, (hosts.get(host) ?? 0) + 1); up.destroy(); client.destroy(); return; }
    if (!client.write(d)) { up.pause(); client.once('drain', () => up.resume()); }
  });
  up.on('end', () => client.end());
  for (const s of [up, client]) s.on('error', () => { up.destroy(); client.destroy(); });
  client.on('close', () => up.destroy());
});
server.listen(8899, '127.0.0.1', () => console.log('proxy up'));
setInterval(() => console.log(`PROXY tunnels ${tunnels}, cut ${cuts}, ${Math.round(total / 1e6)} MB, by host ${JSON.stringify([...hosts])}`), 30000);

// run_smoke.js - run the generated smoke harness and report counts.
const fs = require('fs');

const file = process.argv[2];
if (!file) {
  console.error('usage: node run_smoke.js <smoke.wasm>');
  process.exit(2);
}

(async () => {
  const bytes = fs.readFileSync(file);
  const { instance } = await WebAssembly.instantiate(bytes, {});
  const e = instance.exports;
  const rc = e.run_smoke();
  const ran = e.get_ran();
  const faults = e.get_faults();
  const halts = e.get_halts();

  console.log(`ran=${ran} faults=${faults} halts=${halts} rc=${rc}`);
  if (rc === 0) {
    console.log('PASS smoke');
    process.exit(0);
  }
  console.log('FAIL smoke');
  process.exit(1);
})();

const assert = require('node:assert/strict');
const path = require('node:path');
const n = require(path.join(__dirname, '..', 'recursos', 'web', 'divisao_numeros.js'));

// Distinguir vazio/NaN de zero.
for (const vazio of ['', '   ', 'NaN', 'abc', null, undefined]) {
  assert.equal(n.lerNumero(vazio), null, `vazio/invalido: ${String(vazio)}`);
}
assert.equal(n.lerNumero('0'), 0);
assert.equal(n.lerNumero('0,0'), 0);
assert.equal(n.lerNumero(0), 0);
assert.equal(n.lerNumero('1,25'), 1.25);

let r = n.validarNumero('0', { rotulo: 'a folga', min: 0, max: 1 });
assert.equal(r.ok, true);
assert.equal(r.valor, 0);
assert.equal(r.erro, null);
r = n.validarNumero('', { rotulo: 'a folga', min: 0, max: 1 });
assert.equal(r.ok, false);
assert.match(r.erro, /numérico/);
r = n.validarNumero('-0,01', { rotulo: 'a folga', min: 0, max: 1 });
assert.equal(r.ok, false);
r = n.validarNumero('1,01', { rotulo: 'a folga', min: 0, max: 1 });
assert.equal(r.ok, false);
r = n.validarNumero('2,5', { rotulo: 'o número', min: 1, max: 8, inteiro: true });
assert.equal(r.ok, false);

const base = {
  ativo: true, tipo: 'pino', numero: '2', diametro_mm: '3', folga_mm: '0',
  profundidade_mm: '0.8', angulo_graus: '0', comprimento_mm: '6', espessura_mm: '1.5',
  rotacao_graus: '',
};
r = n.validarConectores(base, 0.4);
assert.equal(r.ok, true, r.erro);
assert.equal(r.valores.folga_mm, 0);
assert.equal(r.valores.profundidade_mm, 0.8);
assert.equal('rotacao_graus' in r.valores, false);

for (const [campo, valor] of Object.entries({
  numero: '', diametro_mm: '', folga_mm: '', profundidade_mm: '', angulo_graus: '',
  comprimento_mm: '', espessura_mm: '', rotacao_graus: 'abc',
})) {
  r = n.validarConectores({ ...base, [campo]: valor }, 0.4);
  assert.equal(r.ok, false, `campo vazio/invalido devia falhar: ${campo}`);
}
assert.equal(n.validarConectores({ ...base, folga_mm: '0,79' }, 0.4).ok, true);
assert.equal(n.validarConectores({ ...base, profundidade_mm: '0,79' }, 0.4).ok, false);
assert.equal(n.validarConectores({ ...base, profundidade_mm: '0,85' }, 0.5).ok, false);
assert.equal(n.validarConectores({ ...base, tipo: 'encaixe_L', profundidade_mm: '1,8' }, 0.4).ok, false);
assert.equal(n.validarConectores({ ...base, tipo: 'encaixe_L', profundidade_mm: '1,9' }, 0.4).ok, true);
assert.equal(n.validarConectores({ ...base, folga_mm: '2' }, 0.4).ok, false);
assert.equal(n.validarConectores({ ...base, numero: '0' }, 0.4).ok, false);
assert.equal(n.validarConectores({ ativo: false, numero: '', folga_mm: '' }, 0.4).ok, true);
console.log('divisao_numeros: OK');

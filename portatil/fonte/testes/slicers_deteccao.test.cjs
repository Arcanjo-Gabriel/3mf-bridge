// Testes da agrupacao da deteccao de slicers (0.7.3): uma linha por slicer
// real, mesmo quando varias marcas usam o mesmo executavel (OrcaSlicer).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const app = fs.readFileSync(path.join(__dirname, '..', 'recursos', 'web', 'app.js'), 'utf8');
function bloco(nome) {
  const inicio = app.indexOf(`function ${nome}(`);
  assert.ok(inicio >= 0, `funcao em falta: ${nome}`);
  const fim = app.indexOf('\n}', inicio) + 2;
  return app.slice(inicio, fim);
}
const codigo = `${bloco('marcasDeteccao')}\n${bloco('agruparSlicersDeteccao')}\nreturn agruparSlicersDeteccao(det);`;
const agrupar = (det) => new Function('det', codigo)(det);

const det = {
  slicers: {
    anycubic: { marca_id: 'anycubic', marca_nome: 'Anycubic', backend: 'anycubic-slicer-next', slicer_nome: 'Anycubic Slicer Next', slicer_instalado: true, exe: 'C:/Program Files/AnycubicSlicerNext/AnycubicSlicerNext.exe', versao: '2.0.0.7' },
    bambu: { marca_id: 'bambu', marca_nome: 'Bambu Lab', backend: 'bambu-studio', slicer_nome: 'Bambu Studio', slicer_instalado: true, exe: 'C:/Program Files/Bambu Studio/bambu-studio.exe', versao: '02.09.02.65' },
    creality: { marca_id: 'creality', marca_nome: 'Creality', backend: 'orca-slicer', slicer_nome: 'OrcaSlicer', slicer_instalado: true, exe: 'C:/Program Files/OrcaSlicer/orca-slicer.exe', versao: '' },
    prusa: { marca_id: 'prusa', marca_nome: 'Prusa', backend: 'orca-slicer', slicer_nome: 'OrcaSlicer', slicer_instalado: true, exe: 'C:/Program Files/OrcaSlicer/orca-slicer.exe', versao: '' },
    elegoo: { marca_id: 'elegoo', marca_nome: 'Elegoo', backend: 'orca-slicer', slicer_nome: 'OrcaSlicer', slicer_instalado: true, exe: 'C:/Program Files/OrcaSlicer/orca-slicer.exe', versao: '' },
    voron: { marca_id: 'voron', marca_nome: 'Voron', backend: 'orca-slicer', slicer_nome: 'OrcaSlicer', slicer_instalado: true, exe: 'C:/Program Files/OrcaSlicer/orca-slicer.exe', versao: '' },
  },
};
const g = agrupar(det);
assert.equal(g.length, 3, 'devia mostrar 3 slicers, nao 6 marcas');
assert.deepEqual(g.map((x) => x.slicer_nome), ['Anycubic Slicer Next', 'Bambu Studio', 'OrcaSlicer']);
const orca = g.find((x) => x.slicer_nome === 'OrcaSlicer');
assert.deepEqual(orca.marca_ids, ['creality', 'prusa', 'elegoo', 'voron']);
assert.equal(orca.marcas_nomes.length, 4);
assert.equal(orca.exe, 'C:/Program Files/OrcaSlicer/orca-slicer.exe');
assert.equal(orca.slicer_instalado, true);

// Sem executavel comum (caminhos diferentes), as entradas mantem-se separadas.
const det2 = { slicers: {
  creality: { marca_id: 'creality', backend: 'orca-slicer', slicer_nome: 'OrcaSlicer', slicer_instalado: true, exe: 'C:/A/orca-slicer.exe' },
  prusa: { marca_id: 'prusa', backend: 'orca-slicer', slicer_nome: 'OrcaSlicer', slicer_instalado: false, exe: 'C:/B/orca-slicer.exe' },
} };
assert.equal(agrupar(det2).length, 2);

// Fallback sem slicers: continua a mostrar a linha Anycubic.
const g3 = agrupar({ slicer: { slicer_instalado: true, exe: 'C:/Anycubic.exe', versao: '2.0.0.7' } });
assert.equal(g3.length, 1);
assert.equal(g3[0].slicer_nome, 'Anycubic Slicer Next');

console.log('slicers_deteccao: OK');

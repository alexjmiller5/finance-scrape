{ lib, python3, bun, makeWrapper, stdenvNoCC }:

let
  # pdfplumber's test-only inputs pull in pandas-stubs and tables, whose failing tests would block every install.
  python = python3.withPackages (ps: [
    ps.websockets
    ps.httpx
    (ps.pdfplumber.overridePythonAttrs { doCheck = false; })
  ]);
in
stdenvNoCC.mkDerivation {
  pname = "finance-scrape";
  version = "0.1.0";
  src = ./scripts;
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    mkdir -p $out/share/finance-scrape $out/bin
    cp -r . $out/share/finance-scrape/
    rm -f $out/share/finance-scrape/test_*
    makeWrapper ${lib.getExe python} $out/bin/finance-scrape \
      --add-flags $out/share/finance-scrape/finance-scrape.py \
      --prefix PATH : ${lib.makeBinPath [ bun ]}
  '';
  meta = {
    description = "Log into bank, card and points sites and load what they show into soma";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
    mainProgram = "finance-scrape";
  };
}

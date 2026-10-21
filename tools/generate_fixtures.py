"""Write shared binary images and software expectations to build/fixtures/."""

import json
from pathlib import Path

from fpga_python.compiler import compile_source
from fpga_python.vm import run


ROOT = Path(__file__).resolve().parents[1]


def main():
    output = ROOT / "build/fixtures"
    output.mkdir(parents=True, exist_ok=True)
    manifest = []
    for fixture in json.loads((ROOT / "tests/fixtures/programs.json").read_text()):
        program = compile_source(fixture["source"], fixture["name"] + ".py")
        result = run(program, fixture["budget"])
        assert list(result.outputs) == fixture["outputs"]
        assert result.status.name == fixture["status"]
        name = fixture["name"]
        (output / (name + ".fpvm")).write_bytes(program.to_bytes())
        (output / (name + ".txt")).write_text(program.disassemble() + "\n")
        manifest.append({"name": name, "image": name + ".fpvm", "outputs": result.outputs,
                         "status": result.status.name, "instructions": result.instructions,
                         "pc": result.pc, "budget": fixture["budget"]})
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"Wrote {len(manifest)} images and expectations to {output}")


if __name__ == "__main__":
    main()

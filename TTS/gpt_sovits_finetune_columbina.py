from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import yaml


WORKSPACE = Path(__file__).resolve().parents[1]
TTS_DIR = WORKSPACE / "TTS"
ENGINE_DIR = TTS_DIR / "engines" / "GPT-SoVITS"
DATA_DIR = TTS_DIR / "fine_tuning" / "gpt_sovits_clean_v2"
WAV_DIR = DATA_DIR / "wavs"
LIST_PATH = DATA_DIR / "columbina_v2_clean.list"
ROOT_ENV = WORKSPACE / ".env"

VERSION = "v2ProPlus"
EXP_ROOT = ENGINE_DIR / "logs"
SOVITS_WEIGHT_DIR = ENGINE_DIR / "SoVITS_weights_v2ProPlus"
GPT_WEIGHT_DIR = ENGINE_DIR / "GPT_weights_v2ProPlus"

PRETRAINED_GPT = ENGINE_DIR / "GPT_SoVITS" / "pretrained_models" / "s1v3.ckpt"
PRETRAINED_SOVITS_G = ENGINE_DIR / "GPT_SoVITS" / "pretrained_models" / "v2Pro" / "s2Gv2ProPlus.pth"
PRETRAINED_SOVITS_D = ENGINE_DIR / "GPT_SoVITS" / "pretrained_models" / "v2Pro" / "s2Dv2ProPlus.pth"
BERT_DIR = ENGINE_DIR / "GPT_SoVITS" / "pretrained_models" / "chinese-roberta-wwm-ext-large"
HUBERT_DIR = ENGINE_DIR / "GPT_SoVITS" / "pretrained_models" / "chinese-hubert-base"
SV_PATH = ENGINE_DIR / "GPT_SoVITS" / "pretrained_models" / "sv" / "pretrained_eres2netv2w24s4ep4.ckpt"


def main() -> int:
    parser = argparse.ArgumentParser(description="Fine-tune GPT-SoVITS v2ProPlus for the local Columbina voice.")
    parser.add_argument("--exp-name", default="columbina_v2proplus")
    parser.add_argument("--gpu", default="0")
    parser.add_argument("--sovits-epochs", type=int, default=6)
    parser.add_argument("--gpt-epochs", type=int, default=8)
    parser.add_argument("--sovits-batch-size", type=int, default=1)
    parser.add_argument("--gpt-batch-size", type=int, default=2)
    parser.add_argument("--volume-gain-db", type=float, default=12.0)
    parser.add_argument("--list-path", type=Path, default=LIST_PATH)
    parser.add_argument("--wav-dir", type=Path, default=WAV_DIR)
    parser.add_argument("--skip-preprocess", action="store_true")
    parser.add_argument("--no-train-sovits", action="store_true")
    parser.add_argument("--no-train-gpt", action="store_true")
    parser.add_argument("--no-apply-env", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    args.list_path = args.list_path.resolve()
    args.wav_dir = args.wav_dir.resolve()

    validate_inputs(args)
    ensure_dirs()

    exp_dir = EXP_ROOT / args.exp_name
    exp_dir.mkdir(parents=True, exist_ok=True)
    print(f"Workspace: {WORKSPACE}")
    print(f"Engine: {ENGINE_DIR}")
    print(f"Experiment: {exp_dir}")
    print(f"Dataset: {args.list_path}")
    print(f"WAV directory: {args.wav_dir}")

    if not args.skip_preprocess:
        preprocess(args, exp_dir, dry_run=args.dry_run)
    else:
        print("Skipping preprocessing by request.")

    if not args.no_train_sovits:
        train_sovits(args, exp_dir, dry_run=args.dry_run)
    else:
        print("Skipping SoVITS training by request.")

    if not args.no_train_gpt:
        train_gpt(args, exp_dir, dry_run=args.dry_run)
    else:
        print("Skipping GPT training by request.")

    if args.dry_run:
        print("Dry run complete. No training commands were executed.")
        return 0

    sovits = newest_file(SOVITS_WEIGHT_DIR, f"{args.exp_name}_e*_s*.pth")
    gpt = newest_file(GPT_WEIGHT_DIR, f"{args.exp_name}-e*.ckpt")
    if not sovits:
        print(f"Warning: no deployable SoVITS weight found in {SOVITS_WEIGHT_DIR}")
    if not gpt:
        print(f"Warning: no deployable GPT weight found in {GPT_WEIGHT_DIR}")

    if not args.no_apply_env and sovits and gpt:
        update_env(
            ROOT_ENV,
            {
                "GPT_SOVITS_GPT_WEIGHTS": str(gpt),
                "GPT_SOVITS_SOVITS_WEIGHTS": str(sovits),
                "GPT_SOVITS_VOLUME_GAIN_DB": f"{args.volume_gain_db:.1f}",
            },
        )
        print("Updated root .env with latest fine-tuned GPT-SoVITS weights.")
        print(f"GPT weights: {gpt}")
        print(f"SoVITS weights: {sovits}")
        print(f"Volume gain: {args.volume_gain_db:.1f} dB")
    return 0


def validate_inputs(args: argparse.Namespace) -> None:
    required = [
        ENGINE_DIR / "GPT_SoVITS" / "prepare_datasets" / "1-get-text.py",
        ENGINE_DIR / "GPT_SoVITS" / "s2_train.py",
        ENGINE_DIR / "GPT_SoVITS" / "s1_train.py",
        args.list_path,
        args.wav_dir,
        PRETRAINED_GPT,
        PRETRAINED_SOVITS_G,
        PRETRAINED_SOVITS_D,
        BERT_DIR,
        HUBERT_DIR,
        SV_PATH,
    ]
    missing = [path for path in required if not path.exists()]
    if missing:
        formatted = "\n".join(str(path) for path in missing)
        raise SystemExit(f"Missing required GPT-SoVITS training files:\n{formatted}")


def ensure_dirs() -> None:
    EXP_ROOT.mkdir(parents=True, exist_ok=True)
    SOVITS_WEIGHT_DIR.mkdir(parents=True, exist_ok=True)
    GPT_WEIGHT_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)


def preprocess(args: argparse.Namespace, exp_dir: Path, *, dry_run: bool) -> None:
    name2text = exp_dir / "2-name2text.txt"
    semantic = exp_dir / "6-name2semantic.tsv"
    expected_rows = count_dataset_rows(args.list_path)
    minimum_audio_features = max(10, int(expected_rows * 0.85))

    if not name2text.exists() or name2text.stat().st_size < 10:
        run_partitioned_step(
            "text/phoneme prep",
            "GPT_SoVITS/prepare_datasets/1-get-text.py",
            args,
            exp_dir,
            extra_env={"bert_pretrained_dir": rel(BERT_DIR), "version": VERSION},
            outputs=[name2text],
            merge_parts=merge_text_parts,
            dry_run=dry_run,
        )
    else:
        print(f"Text/phoneme prep already exists: {name2text}")

    hubert_dir = exp_dir / "4-cnhubert"
    wav32_dir = exp_dir / "5-wav32k"
    if not has_minimum_files(hubert_dir, ".pt", minimum_audio_features) or not has_minimum_files(
        wav32_dir, ".wav", minimum_audio_features
    ):
        run_partitioned_step(
            "SSL/wav32 feature prep",
            "GPT_SoVITS/prepare_datasets/2-get-hubert-wav32k.py",
            args,
            exp_dir,
            extra_env={"cnhubert_base_dir": rel(HUBERT_DIR), "is_half": "True"},
            outputs=[hubert_dir, wav32_dir],
            dry_run=dry_run,
        )
    else:
        print("SSL/wav32 feature prep already exists.")

    sv_dir = exp_dir / "7-sv_cn"
    minimum_sv_features = max(10, int(count_files(wav32_dir, ".wav") * 0.95))
    if not has_minimum_files(sv_dir, ".pt", minimum_sv_features):
        run_partitioned_step(
            "speaker embedding prep",
            "GPT_SoVITS/prepare_datasets/2-get-sv.py",
            args,
            exp_dir,
            extra_env={"sv_path": rel(SV_PATH), "is_half": "True"},
            outputs=[sv_dir],
            dry_run=dry_run,
        )
    else:
        print("Speaker embedding prep already exists.")

    if not semantic.exists() or semantic.stat().st_size < 31:
        run_partitioned_step(
            "semantic token prep",
            "GPT_SoVITS/prepare_datasets/3-get-semantic.py",
            args,
            exp_dir,
            extra_env={
                "pretrained_s2G": rel(PRETRAINED_SOVITS_G),
                "s2config_path": "GPT_SoVITS/configs/s2v2ProPlus.json",
                "is_half": "True",
            },
            outputs=[semantic],
            merge_parts=merge_semantic_parts,
            dry_run=dry_run,
        )
    else:
        print(f"Semantic token prep already exists: {semantic}")


def run_partitioned_step(
    label: str,
    script: str,
    args: argparse.Namespace,
    exp_dir: Path,
    *,
    extra_env: dict[str, str],
    outputs: list[Path],
    merge_parts=None,
    dry_run: bool,
) -> None:
    print(f"Starting {label}...")
    env = common_env(args, exp_dir)
    env.update(extra_env)
    run_python_script(script, env=env, dry_run=dry_run)
    if merge_parts and not dry_run:
        merge_parts(exp_dir)
    if not dry_run:
        for output in outputs:
            if not output.exists():
                raise SystemExit(f"{label} did not create expected output: {output}")


def common_env(args: argparse.Namespace, exp_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "CUDA_VISIBLE_DEVICES": args.gpu,
            "_CUDA_VISIBLE_DEVICES": args.gpu,
            "is_half": "True",
            "version": VERSION,
            "inp_text": str(args.list_path),
            "inp_wav_dir": str(args.wav_dir),
            "exp_name": args.exp_name,
            "opt_dir": rel(exp_dir),
            "i_part": "0",
            "all_parts": "1",
        }
    )
    apply_engine_pythonpath(env)
    return env


def train_sovits(args: argparse.Namespace, exp_dir: Path, *, dry_run: bool) -> None:
    config_path = exp_dir / "tmp_s2_v2proplus_columbina.json"
    (exp_dir / f"logs_s2_{VERSION}").mkdir(parents=True, exist_ok=True)
    base_config = json.loads((ENGINE_DIR / "GPT_SoVITS" / "configs" / "s2v2ProPlus.json").read_text())
    base_config["train"]["batch_size"] = args.sovits_batch_size
    base_config["train"]["epochs"] = args.sovits_epochs
    base_config["train"]["fp16_run"] = True
    base_config["train"]["text_low_lr_rate"] = 0.4
    base_config["train"]["pretrained_s2G"] = rel(PRETRAINED_SOVITS_G)
    base_config["train"]["pretrained_s2D"] = rel(PRETRAINED_SOVITS_D)
    base_config["train"]["if_save_latest"] = True
    base_config["train"]["if_save_every_weights"] = True
    base_config["train"]["save_every_epoch"] = 1
    base_config["train"]["gpu_numbers"] = args.gpu
    base_config["train"]["grad_ckpt"] = False
    base_config["data"]["exp_dir"] = rel(exp_dir)
    base_config["s2_ckpt_dir"] = rel(exp_dir)
    base_config["save_weight_dir"] = rel(SOVITS_WEIGHT_DIR)
    base_config["model"]["version"] = VERSION
    base_config["name"] = args.exp_name
    base_config["version"] = VERSION
    config_path.write_text(json.dumps(base_config, indent=2), encoding="utf-8")

    print(f"Starting SoVITS training: epochs={args.sovits_epochs}, batch={args.sovits_batch_size}")
    env = training_env(args)
    env["GSV_S2_NUM_WORKERS"] = "0"
    run_python_script("GPT_SoVITS/s2_train.py", ["--config", rel(config_path)], env=env, dry_run=dry_run)


def train_gpt(args: argparse.Namespace, exp_dir: Path, *, dry_run: bool) -> None:
    config_path = exp_dir / "tmp_s1_v2proplus_columbina.yaml"
    base_config = yaml.safe_load((ENGINE_DIR / "GPT_SoVITS" / "configs" / "s1longer-v2.yaml").read_text())
    base_config["train"]["batch_size"] = args.gpt_batch_size
    base_config["train"]["epochs"] = args.gpt_epochs
    base_config["train"]["precision"] = "16-mixed"
    base_config["train"]["save_every_n_epoch"] = 1
    base_config["train"]["if_save_every_weights"] = True
    base_config["train"]["if_save_latest"] = True
    base_config["train"]["if_dpo"] = False
    base_config["train"]["half_weights_save_dir"] = rel(GPT_WEIGHT_DIR)
    base_config["train"]["exp_name"] = args.exp_name
    base_config["data"]["num_workers"] = 0
    base_config["pretrained_s1"] = rel(PRETRAINED_GPT)
    base_config["train_semantic_path"] = rel(exp_dir / "6-name2semantic.tsv")
    base_config["train_phoneme_path"] = rel(exp_dir / "2-name2text.txt")
    base_config["output_dir"] = rel(exp_dir / f"logs_s1_{VERSION}")
    config_path.write_text(yaml.safe_dump(base_config, sort_keys=False), encoding="utf-8")

    print(f"Starting GPT training: epochs={args.gpt_epochs}, batch={args.gpt_batch_size}")
    env = training_env(args)
    env["hz"] = "25hz"
    env["GSV_S1_NUM_WORKERS"] = "0"
    run_python_script("GPT_SoVITS/s1_train.py", ["--config_file", rel(config_path)], env=env, dry_run=dry_run)


def training_env(args: argparse.Namespace) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "CUDA_VISIBLE_DEVICES": args.gpu,
            "_CUDA_VISIBLE_DEVICES": args.gpu,
            "is_half": "True",
            "version": VERSION,
        }
    )
    apply_engine_pythonpath(env)
    return env


def apply_engine_pythonpath(env: dict[str, str]) -> None:
    paths = [
        ENGINE_DIR,
        ENGINE_DIR / "GPT_SoVITS",
        ENGINE_DIR / "GPT_SoVITS" / "BigVGAN",
        ENGINE_DIR / "tools",
        ENGINE_DIR / "tools" / "asr",
        ENGINE_DIR / "tools" / "uvr5",
    ]
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([*(str(path) for path in paths), existing]).strip(os.pathsep)
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        env["PATH"] = f"{ffmpeg.parent}{os.pathsep}{env.get('PATH', '')}"
    temp = ENGINE_DIR / "TEMP"
    temp.mkdir(parents=True, exist_ok=True)
    env["TEMP"] = str(temp)
    env["TMP"] = str(temp)


def find_ffmpeg() -> Path | None:
    direct = shutil.which("ffmpeg")
    if direct:
        return Path(direct)
    local_appdata = os.environ.get("LOCALAPPDATA")
    if not local_appdata:
        return None
    winget_root = Path(local_appdata) / "Microsoft" / "WinGet" / "Packages"
    if not winget_root.exists():
        return None
    matches = sorted(
        winget_root.rglob("ffmpeg.exe"),
        key=lambda path: ("full_build" not in str(path).lower(), len(str(path))),
    )
    return matches[0] if matches else None


def run_python_script(script: str, extra_args: list[str] | None = None, *, env: dict[str, str], dry_run: bool) -> None:
    command = [sys.executable, "-s", script, *(extra_args or [])]
    print("Command:", " ".join(command))
    if dry_run:
        return
    started = time.perf_counter()
    result = subprocess.run(command, cwd=ENGINE_DIR, env=env)
    elapsed = time.perf_counter() - started
    if result.returncode != 0:
        raise SystemExit(f"Command failed with exit code {result.returncode}: {' '.join(command)}")
    print(f"Finished in {elapsed / 60.0:.1f} min: {script}")


def merge_text_parts(exp_dir: Path) -> None:
    merge_plain_parts(exp_dir, "2-name2text", header=None)


def merge_semantic_parts(exp_dir: Path) -> None:
    merge_plain_parts(exp_dir, "6-name2semantic", header="item_name\tsemantic_audio")


def merge_plain_parts(exp_dir: Path, stem: str, *, header: str | None) -> None:
    part_paths = sorted(exp_dir.glob(f"{stem}-*.txt" if stem != "6-name2semantic" else f"{stem}-*.tsv"))
    output = exp_dir / ("6-name2semantic.tsv" if stem == "6-name2semantic" else f"{stem}.txt")
    lines: list[str] = []
    if header is not None:
        lines.append(header)
    for path in part_paths:
        content = path.read_text(encoding="utf-8").strip()
        if content:
            lines.extend(line for line in content.splitlines() if line.strip())
    if len(lines) <= (1 if header else 0):
        raise SystemExit(f"No rows were produced while merging {stem} parts in {exp_dir}")
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for path in part_paths:
        path.unlink(missing_ok=True)


def has_minimum_files(path: Path, suffix: str, minimum: int) -> bool:
    return count_files(path, suffix) >= minimum


def count_files(path: Path, suffix: str) -> int:
    return sum(1 for item in path.glob(f"*{suffix}") if item.is_file()) if path.exists() else 0


def count_dataset_rows(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def newest_file(directory: Path, pattern: str) -> Path | None:
    if not directory.exists():
        return None
    files = [path for path in directory.glob(pattern) if path.is_file()]
    if not files:
        return None
    return max(files, key=lambda path: path.stat().st_mtime)


def update_env(path: Path, updates: dict[str, str]) -> None:
    if path.exists():
        lines = path.read_text(encoding="utf-8").splitlines()
    else:
        lines = []
    seen: set[str] = set()
    output: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            output.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            output.append(f"{key}={updates[key]}")
            seen.add(key)
        else:
            output.append(line)
    if output and output[-1].strip():
        output.append("")
    for key, value in updates.items():
        if key not in seen:
            output.append(f"{key}={value}")
    path.write_text("\n".join(output).rstrip() + "\n", encoding="utf-8")


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ENGINE_DIR.resolve()).as_posix()
    except ValueError:
        return str(path)


if __name__ == "__main__":
    raise SystemExit(main())

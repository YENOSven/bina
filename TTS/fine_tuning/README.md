# Columbina GPT-SoVITS Fine-Tuning Data

Current retained data:

```text
gpt_sovits_clean_v3/
gpt_sovits_v3_sources/
gpt_sovits_clean_v2/
user_voice_intake/
source_inventory/
```

The current runtime does not need this folder. It is kept only so the GPT-SoVITS voice can be retrained later without rebuilding the clean dataset from scratch.

Current clean-v3 dataset:

```text
TTS/fine_tuning/gpt_sovits_clean_v3/columbina_v3_clean.list
TTS/fine_tuning/gpt_sovits_clean_v3/columbina_v3_holdout.list
TTS/fine_tuning/gpt_sovits_clean_v3/wavs
```

V3 contains 377 training clips (28.78 minutes) and 15 held-out clips (1.29 minutes). Sources are hash-deduplicated, acoustically filtered, transcript-checked with Faster-Whisper, and gently leveled without compression or aggressive peak normalization. The previous clean-v2 data remains available as a rollback.

Fine-tuning launcher:

```powershell
cd C:\Users\alanl\OneDrive\Documents\Columbina
.\TTS\start_gpt_sovits_columbina_finetune.ps1
```

The launcher defaults to the v3 list, five SoVITS epochs, and eight GPT epochs. The deployed pair keeps the existing `columbina_v2proplus-e8.ckpt` GPT checkpoint and uses `columbina_v3clean_e5_s1885.pth` for SoVITS; the newly trained GPT checkpoints scored lower and are not active.

Removed during cleanup:

- old Chatterbox LoRA/tooling artifacts
- old Piper checkpoints/runs/exported voice
- generated benchmark/output WAVs
- old comparison model files

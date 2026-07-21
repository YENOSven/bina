# GPT-SoVITS v2ProPlus Status

Current production voice path:

```text
Qwen3 reply -> GPT-SoVITS v2ProPlus API -> raw PCM playback
```

Runtime pieces kept:

- `TTS\engines\GPT-SoVITS`
- `TTS\engines\gpt_sovits_v2proplus_venv`
- `TTS\voice_refs\columbina_core_10s.wav`
- `TTS\fine_tuning\gpt_sovits_clean_v3`
- `TTS\fine_tuning\gpt_sovits_clean_v2`
- `TTS\start_gpt_sovits_v2proplus_api.ps1`
- `TTS\setup_gpt_sovits_v2proplus.ps1`
- `TTS\start_gpt_sovits_columbina_finetune.ps1`

The daily `realtime` launcher profile uses:

```text
GPT_SOVITS_STREAMING_MODE=3
GPT_SOVITS_MEDIA_TYPE=raw
GPT_SOVITS_OVERLAP_LENGTH=8
GPT_SOVITS_MIN_CHUNK_LENGTH=48
```

The completed-WAV baseline and `.env` fallback use:

```text
GPT_SOVITS_STREAMING_MODE=1
GPT_SOVITS_MEDIA_TYPE=raw
GPT_SOVITS_VOLUME_GAIN_DB=7.0
GPT_SOVITS_SEED=1234
GPT_SOVITS_EMPTY_CACHE_INTERVAL=4
```

`streaming_mode=1` is the quality reference transport. Fixed-seed tests on this RTX 4060 produced byte-identical PCM for modes 0 and 1. Mode 3 is used only by the realtime profile because it exposes PCM early enough for playback to begin during synthesis; `-Profile balanced` remains the direct comparison and rollback.

Warmed one-sentence benchmark:

| Mode | Total synthesis | Output quality |
| --- | ---: | --- |
| 0 | 1.75-1.81 s | Reference |
| 1 | 1.38-1.41 s | Byte-identical to mode 0 |
| 2 | 1.43 s | Semantic streaming; joins may sound stitched |
| 3 | 1.64 s total, 0.58 s first bytes | Fastest start; lowest quality |

The runtime releases GPT-SoVITS's unused CUDA cache every fourth request instead of forcing allocator cleanup after every utterance. Set `GPT_SOVITS_EMPTY_CACHE_INTERVAL=1` if VRAM pressure appears.

Fine-tuning now defaults to the retained clean-v3 dataset:

```text
TTS\fine_tuning\gpt_sovits_clean_v3\columbina_v3_clean.list
TTS\fine_tuning\gpt_sovits_clean_v3\wavs
```

## Clean V3 Selection

The v3 corpus was rebuilt from 924 isolated English voice files. Acoustic filtering, exact and near-duplicate removal, transcript verification, and conversational-delivery filtering produced 377 training clips (28.78 minutes) plus 15 held-out clips (1.29 minutes). Normalization targets `-18.5 dBFS`, limits gain to `+/-4 dB`, and caps peaks at `-2.5 dBFS`; it does not compress or peak-max every clip.

The benchmark used four fixed natural lines, a fixed seed, local ASR intelligibility, ERes2Net speaker similarity, waveform checks, and synthesis latency. The selected deployment changes only the SoVITS checkpoint:

| Pair | Score | Speaker similarity | ASR similarity | Synthesis | RTF |
| --- | ---: | ---: | ---: | ---: | ---: |
| GPT e8 + clean-v2 SoVITS e5 | 0.9032 | 0.8232 | 0.9865 | 1.96 s | 0.384 |
| GPT e8 + clean-v3 SoVITS e5 | **0.9089** | **0.8352** | 0.9850 | **1.45 s** | **0.288** |

The existing GPT e8 checkpoint beat the newly trained GPT e4/e6/e8 candidates, so retaining it gives the strongest measured pair. Runtime model size, precision, API, and v2ProPlus compute requirements are unchanged. Full reports and audition WAVs are in `TTS\fine_tuning\gpt_sovits_clean_v3\benchmark` and `benchmark_baseline`.

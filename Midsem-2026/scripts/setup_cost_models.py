"""One-time download only. Forecast workers use local_files_only=True."""
from pathlib import Path
from huggingface_hub import snapshot_download

if __name__=='__main__':
    destination=Path(__file__).resolve().parents[1]/'data/models/chronos-bolt-tiny'
    snapshot_download('amazon/chronos-bolt-tiny',local_dir=destination,
        allow_patterns=['config.json','model.safetensors','generation_config.json'])
    print('Chronos weights installed:',destination)

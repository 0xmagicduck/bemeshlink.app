"""Commit the static Space and one new snapshot without replacing its history."""
import os
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.errors import RemoteEntryNotFoundError

from export import export


def publish(report):
    repo = "evil2root/bemeshlink-validation"
    token = os.environ["HF_TOKEN"]
    api = HfApi(token=token)
    api.create_repo(repo, repo_type="space", space_sdk="static", private=False, exist_ok=True)
    info = api.space_info(repo)
    if info.private:
        raise ValueError(f"{repo} must be public")
    index = "snapshots/index.json"
    with TemporaryDirectory() as temp:
        stage = Path(temp) / "space"
        shutil.copytree(Path(__file__).with_name("space"), stage)
        shutil.copyfile(Path(__file__).parents[2] / "LICENSE", stage / "LICENSE")
        try:
            previous = hf_hub_download(repo, index, repo_type="space", revision=info.sha, token=token)
        except RemoteEntryNotFoundError:
            pass
        else:
            (stage / index).parent.mkdir()
            shutil.copyfile(previous, stage / index)
        revision = export(report, stage)
        commit = api.upload_folder(repo_id=repo, repo_type="space", folder_path=stage,
                                   parent_commit=info.sha, commit_message=f"BeMeshLink {revision}",
                                   commit_description=f"GitHub source: {os.environ.get('GITHUB_SHA', 'local publish')}")
        print(commit.commit_url)


if __name__ == "__main__":
    publish(Path(sys.argv[1]))

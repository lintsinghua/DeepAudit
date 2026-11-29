from dataclasses import dataclass

import docker
from docker.errors import ImageNotFound

from .models import SandboxProfile


@dataclass(frozen=True)
class SandboxImageSelection:
    profile: SandboxProfile
    fallback_notice: str | None = None

    @property
    def image(self) -> str:
        return self.profile.image


class SandboxImageRouter:
    def __init__(self, client: docker.DockerClient | None = None):
        self._client = client

    def route(self, languages: list[str], engine_mode: str = "standard") -> SandboxImageSelection:
        names = {name.strip().casefold() for name in languages}
        if engine_mode in ("deep_joern", "deep_codeql"):
            profile, features = SandboxProfile.DEEP, "deep analysis tools"
        elif names & {"java", "kotlin", "go", "golang"}:
            profile, features = SandboxProfile.JVM_GO, "Java, Kotlin and Go LSP tools"
        elif names & {"c", "cpp", "c++", "rust"}:
            profile, features = SandboxProfile.NATIVE, "native-language LSP tools"
        else:
            return SandboxImageSelection(SandboxProfile.BASE)

        client = self._client or docker.from_env()
        try:
            client.images.get(profile.image)
        except ImageNotFound:
            return SandboxImageSelection(
                SandboxProfile.BASE,
                f"Using {SandboxProfile.BASE.image}. Pull {profile.image} to enable {features}.",
            )
        finally:
            if self._client is None:
                client.close()
        return SandboxImageSelection(profile)

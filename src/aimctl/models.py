from typing import Literal, Optional, Dict, List
from pydantic import BaseModel, Field, ConfigDict


class Endpoint(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    type: Literal["ollama", "vllm"]
    location: Literal["docker", "host", "remote"]
    port: Optional[int] = None
    ssh_host: Optional[str] = None
    remote_port: Optional[int] = None
    local_port: Optional[int] = None
    api_base: Optional[str] = None
    key_ref: Optional[str] = None


class ModelEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    name: str
    endpoint: str
    model: str


class GlobalDefaults(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    temperature: float = 0.7
    max_tokens: int = 4096
    request_timeout: int = 300


class Settings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    
    models_path: str = Field(default="~/.cache/aimctl/ollama_models")
    litellm_port: int = 4040
    endpoints: Dict[str, Endpoint] = Field(default_factory=dict)
    models: List[ModelEntry] = Field(default_factory=list)
    defaults: GlobalDefaults = Field(default_factory=GlobalDefaults)

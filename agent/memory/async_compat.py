"""Adapta el checkpointer sincrono (exigido por el contrato) a graph.astream()."""

import asyncio

from langgraph.checkpoint.base import BaseCheckpointSaver


class AsyncCompatCheckpointer(BaseCheckpointSaver):
    def __init__(self, sync_checkpointer):
        super().__init__()
        self._sync = sync_checkpointer

    def get_tuple(self, config):
        return self._sync.get_tuple(config)

    def list(self, config, *, filter=None, before=None, limit=None):
        return self._sync.list(config, filter=filter, before=before, limit=limit)

    def put(self, config, checkpoint, metadata, new_versions):
        return self._sync.put(config, checkpoint, metadata, new_versions)

    def put_writes(self, config, writes, task_id, task_path=""):
        return self._sync.put_writes(config, writes, task_id, task_path)

    async def aget_tuple(self, config):
        return await asyncio.to_thread(self._sync.get_tuple, config)

    async def aput(self, config, checkpoint, metadata, new_versions):
        return await asyncio.to_thread(self._sync.put, config, checkpoint, metadata, new_versions)

    async def aput_writes(self, config, writes, task_id, task_path=""):
        return await asyncio.to_thread(self._sync.put_writes, config, writes, task_id, task_path)

    async def alist(self, config, *, filter=None, before=None, limit=None):
        resultados = await asyncio.to_thread(
            lambda: list(self._sync.list(config, filter=filter, before=before, limit=limit))
        )
        for item in resultados:
            yield item

from typing import Dict, Tuple

from ..signer import Signer
from .base import BaseTask


class DailyTask(BaseTask):
    def __init__(self, session, logger, config):
        super().__init__(session, logger, config)
        self.api = {
            "task_data": "https://interface.music.163.com/api/music/partner/daily/task/get"
        }

    def execute(self) -> bool:
        try:
            self.complete_daily_tasks()
            return True
        except Exception as e:
            self.logger.error(f"执行每日任务失败: {str(e)}")
            return False

    def complete_daily_tasks(self) -> str:
        complete, task_data = self._get_daily_tasks()
        if not complete:
            self._process_tasks(task_data)
            complete, refreshed = self._get_daily_tasks()
            if not complete or refreshed["id"] != task_data["id"]:
                raise RuntimeError("基础评分尚未全部完成，等待下次补跑")
        return task_data["id"]

    def _get_daily_tasks(self) -> Tuple[bool, Dict]:
        """获取每日任务"""
        response = self.session.get(url=self.api["task_data"], timeout=30).json()
        task_data = response.get("data")
        if response.get("code") != 200 or not task_data or not task_data.get("id"):
            raise RuntimeError("获取基础评分任务失败")

        count = task_data["count"]
        completed_count = task_data["completedCount"]
        if count <= 0 or not 0 <= completed_count <= count:
            raise RuntimeError("基础评分任务数量异常")
        today_task = f"[{completed_count}/{count}]"
        complete = count == completed_count
        
        self.logger.info(f'今日任务：{"已完成" if complete else "未完成"}{today_task}')
        return complete, task_data

    def _process_tasks(self, task_data: Dict) -> None:
        """处理未完成的任务"""
        self.logger.info("开始评分...")
        signer = Signer(self.session, task_data["id"], self.logger, self.config)
        
        for task in task_data.get("works", []):
            work = task["work"]
            if task["completed"]:
                self.logger.info(f'{work["name"]}「{work["authorName"]}」已有评分：{int(task["score"])}分')
            else:
                signer.sign(work)

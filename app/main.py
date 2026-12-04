import asyncio
from contextlib import asynccontextmanager
from datetime import date

from .trader import run


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(run(), name="quantnifty-trader")
    app.state.trader_task = task
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            app.state.trader_task = None


try:
    from fastapi import FastAPI, HTTPException
    from .daily_reports import write_daily_report

    app = FastAPI(
        title="QuantNifty",
        version="1.1",
        lifespan=lifespan,
        description="PAPER trading monitor and read-only daily audit reports.",
    )

    @app.get("/health")
    async def health():
        task = getattr(app.state, "trader_task", None)
        if task is None:
            raise HTTPException(status_code=503, detail="trader task is not running")
        if task.done():
            if task.cancelled():
                detail = "trader task was cancelled"
            else:
                error = task.exception()
                detail = (
                    f"trader task failed: {type(error).__name__}"
                    if error is not None else "trader task has stopped"
                )
            raise HTTPException(status_code=503, detail=detail)
        return {"status": "ok", "service": "quantnifty", "trader_task": "running"}

    @app.get("/reports/{trading_date}")
    async def daily_report(trading_date: str):
        """Generate/read a local daily report. Keep the forwarded Codespace port private."""
        try:
            day = date.fromisoformat(trading_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Date must use YYYY-MM-DD")
        if day > date.today():
            raise HTTPException(status_code=400, detail="Future reports are not available")
        return write_daily_report(day)

except ImportError:
    # Keep the local CLI path usable when web dependencies are absent.
    app = None


if __name__ == "__main__":
    asyncio.run(run())

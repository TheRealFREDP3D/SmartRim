using System;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Threading;
using Newtonsoft.Json.Linq;
using Verse;

namespace SmartRimMod
{
    public sealed class MainThreadJob
    {
        public Func<JToken?> Work = null!;
        public JToken? Result;
        public Exception? Error;
        public readonly ManualResetEventSlim Done = new ManualResetEventSlim(false);
        public int DelayFrames;
        public volatile bool Cancelled;

        public void Cancel()
        {
            Cancelled = true;
            Done.Set();
        }
    }

    public static class MainThreadQueue
    {
        private static readonly ConcurrentQueue<MainThreadJob> Queue = new ConcurrentQueue<MainThreadJob>();
        private static readonly ConcurrentQueue<MainThreadJob> Delayed = new ConcurrentQueue<MainThreadJob>();
        private static int _frameCount;
        private static long _lastDrainTicks;
        public static int FrameCount => _frameCount;
        public static bool MainThreadAlive =>
            _frameCount > 0 &&
            (Stopwatch.GetTimestamp() - Interlocked.Read(ref _lastDrainTicks)) <
            Stopwatch.Frequency * 5;

        public static JToken? Run(Func<JToken?> work, int timeoutMs = 30000, int delayFrames = 0)
        {
            if (delayFrames <= 0 && UnityData.IsInMainThread)
            {
                try
                {
                    return work();
                }
                catch (Exception ex)
                {
                    Log.Error($"[SmartRim] Main-thread job failed: {ex.Message}");
                    throw;
                }
            }

            var job = new MainThreadJob { Work = work, DelayFrames = delayFrames };
            Queue.Enqueue(job);
            if (!job.Done.Wait(timeoutMs))
            {
                job.Cancel();
                throw new TimeoutException($"main thread did not run the job within {timeoutMs} ms");
            }
            if (job.Cancelled)
                throw new TimeoutException("main thread job was cancelled");
            if (job.Error != null) throw job.Error;
            return job.Result;
        }

        public static JToken? Run(Action work, int timeoutMs = 30000)
        {
            return Run(() => { work(); return null; }, timeoutMs);
        }

        public static void Enqueue(Action work)
        {
            Queue.Enqueue(new MainThreadJob
            {
                Work = () => { work(); return null; }
            });
        }

        public static void Drain(int budgetMs = 8)
        {
            Interlocked.Increment(ref _frameCount);
            Interlocked.Exchange(ref _lastDrainTicks, Stopwatch.GetTimestamp());
            var sw = Stopwatch.StartNew();

            int n = Delayed.Count;
            for (int i = 0; i < n; i++)
            {
                if (!Delayed.TryDequeue(out var d)) break;
                if (d.Cancelled) { d.Done.Set(); continue; }
                if (--d.DelayFrames > 0) Delayed.Enqueue(d); else Queue.Enqueue(d);
            }

            while (sw.ElapsedMilliseconds < budgetMs && Queue.TryDequeue(out var job))
            {
                if (job.Cancelled) { job.Done.Set(); continue; }
                try
                {
                    job.Result = job.Work();
                }
                catch (Exception ex)
                {
                    job.Error = ex;
                    Log.Error($"[SmartRim] Main-thread job failed: {ex.Message}");
                }
                finally
                {
                    job.Done.Set();
                }
            }
        }
    }
}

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
    }

    public static class MainThreadQueue
    {
        private static readonly ConcurrentQueue<MainThreadJob> Queue = new ConcurrentQueue<MainThreadJob>();
        private static readonly ConcurrentQueue<MainThreadJob> Delayed = new ConcurrentQueue<MainThreadJob>();
        public static int FrameCount;
        public static bool MainThreadAlive => FrameCount > 0;
        private static long _lastDrainTicks;

        public static JToken? Run(Func<JToken?> work, int timeoutMs = 30000, int delayFrames = 0)
        {
            var job = new MainThreadJob { Work = work, DelayFrames = delayFrames };
            Queue.Enqueue(job);
            if (!job.Done.Wait(timeoutMs))
                throw new TimeoutException($"main thread did not run the job within {timeoutMs} ms");
            if (job.Error != null) throw job.Error;
            return job.Result;
        }

        public static void Drain(int budgetMs = 200)
        {
            FrameCount++;
            _lastDrainTicks = Stopwatch.GetTimestamp();
            var sw = Stopwatch.StartNew();

            int n = Delayed.Count;
            for (int i = 0; i < n; i++)
            {
                if (!Delayed.TryDequeue(out var d)) break;
                if (--d.DelayFrames > 0) Delayed.Enqueue(d); else Queue.Enqueue(d);
            }

            while (sw.ElapsedMilliseconds < budgetMs && Queue.TryDequeue(out var job))
            {
                if (job.DelayFrames > 0) { Delayed.Enqueue(job); continue; }
                try { job.Result = job.Work(); }
                catch (Exception ex) { job.Error = ex; }
                finally { job.Done.Set(); }
            }

            // Log every 600 frames (~10 seconds) that queue is alive
            if (FrameCount % 600 == 0)
            {
                System.Diagnostics.Debug.WriteLine($"[SmartRim] MainThreadQueue alive: frame={FrameCount}, queue={Queue.Count}, delayed={Delayed.Count}");
            }
        }
    }
}
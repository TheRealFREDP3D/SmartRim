using HarmonyLib;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Verse;

namespace SmartRimMod
{
    [StaticConstructorOnStartup]
    public static class SmartRimMod
    {
        private const int Port = 8788;
        private const int MaxBodyBytes = 1024 * 1024;
        private const int MaxQueuedRequests = 64;

        private sealed class ServerGeneration
        {
            public readonly int Id;
            public readonly HttpListener Listener = new HttpListener();
            public readonly Queue<HttpListenerContext> Requests = new Queue<HttpListenerContext>();
            public readonly AutoResetEvent Signal = new AutoResetEvent(false);
            public volatile bool Running;
            public Thread? ListenerThread;
            public Thread? DispatcherThread;

            public ServerGeneration(int id)
            {
                Id = id;
                Listener.Prefixes.Add($"http://localhost:{Port}/");
            }
        }

        private static readonly object _serverLock = new object();
        private static ServerGeneration? _generation;
        private static int _nextGeneration;

        static SmartRimMod()
        {
            Harmony harmony = new Harmony("SmartRimMod");
            harmony.PatchAll();

            StateMethods.Register();
            GameActionMethods.Register();
            CounselorMethods.Register();
            TimeMethods.Register();
            UiMethods.Register();
            HealthMethods.Register();
            ReflexMethods.Register();
            FullAutoMethods.Register();
            TaskMethods.Register();
        }

        public static bool IsRunning
        {
            get
            {
                lock (_serverLock)
                    return _generation?.Running == true;
            }
        }

        public static void ConfigureServer()
        {
            if (SmartRimModClass.Settings != null && SmartRimModClass.Settings.ServerEnabled)
                StartServer();
            else
                StopServer();
        }

        public static void StartServer()
        {
            ServerGeneration generation;
            lock (_serverLock)
            {
                if (_generation?.Running == true) return;
                if (SmartRimModClass.Settings != null && !SmartRimModClass.Settings.ServerEnabled)
                {
                    Log.Message("[SmartRim] HTTP server is disabled in settings.");
                    return;
                }

                generation = new ServerGeneration(Interlocked.Increment(ref _nextGeneration));
                try
                {
                    // Materialize the shared token before Python can attempt its
                    // first authenticated request on a fresh profile.
                    _ = ModAuth.Token;
                    generation.Listener.Start();
                }
                catch (Exception ex)
                {
                    Log.Error($"[SmartRim] HTTP server failed to start: {ex.Message}");
                    try { generation.Listener.Close(); } catch { }
                    return;
                }

                generation.Running = true;
                generation.ListenerThread = new Thread(() => ListenerLoop(generation))
                {
                    IsBackground = true,
                    Name = $"SmartRim-HTTP-Listener-{generation.Id}"
                };
                generation.DispatcherThread = new Thread(() => DispatcherLoop(generation))
                {
                    IsBackground = true,
                    Name = $"SmartRim-HTTP-Dispatcher-{generation.Id}"
                };
                _generation = generation;
                generation.ListenerThread.Start();
                generation.DispatcherThread.Start();
                Log.Message($"[SmartRim] HTTP server started on http://localhost:{Port}/ (generation {generation.Id}).");
            }
        }

        public static void StopServer()
        {
            ServerGeneration? generation;
            lock (_serverLock)
            {
                generation = _generation;
                if (generation == null) return;
                generation.Running = false;
                _generation = null;
                generation.Signal.Set();
                try { generation.Listener.Stop(); } catch { }
            }

            while (true)
            {
                HttpListenerContext context;
                lock (generation.Requests)
                {
                    if (generation.Requests.Count == 0) break;
                    context = generation.Requests.Dequeue();
                }
                try { context.Response.Abort(); } catch { }
            }

            if (generation.ListenerThread != null && generation.ListenerThread != Thread.CurrentThread)
                generation.ListenerThread.Join(2000);
            if (generation.DispatcherThread != null && generation.DispatcherThread != Thread.CurrentThread)
                generation.DispatcherThread.Join(2000);
            try { generation.Listener.Close(); } catch { }
            Log.Message($"[SmartRim] HTTP server stopped (generation {generation.Id}).");
        }

        private static void ListenerLoop(ServerGeneration generation)
        {
            while (generation.Running)
            {
                try
                {
                    HttpListenerContext context = generation.Listener.GetContext();
                    bool accepted;
                    lock (generation.Requests)
                    {
                        accepted = generation.Running && generation.Requests.Count < MaxQueuedRequests;
                        if (accepted) generation.Requests.Enqueue(context);
                    }
                    if (accepted) generation.Signal.Set();
                    else WriteErrorResponse(context, 503, "Server busy");
                }
                catch (HttpListenerException) when (!generation.Running)
                {
                    break;
                }
                catch (ObjectDisposedException) when (!generation.Running)
                {
                    break;
                }
                catch (Exception ex)
                {
                    Log.Error($"[SmartRim] Listener error: {ex.Message}");
                }
            }
        }

        private static void DispatcherLoop(ServerGeneration generation)
        {
            while (generation.Running)
            {
                generation.Signal.WaitOne(100);
                if (!generation.Running) break;
                HttpListenerContext context;
                lock (generation.Requests)
                {
                    if (generation.Requests.Count == 0) continue;
                    context = generation.Requests.Dequeue();
                }

                try
                {
                    HandleRequest(context);
                }
                catch (Exception ex)
                {
                    Log.Error($"[SmartRim] Request handling error: {ex.Message}");
                    WriteErrorResponse(context, 500, "Internal server error");
                }
            }
        }

        private static void HandleRequest(HttpListenerContext context)
        {
            if (!ModAuth.IsAuthorized(context.Request))
            {
                WriteErrorResponse(context, 401, "Unauthorized");
                return;
            }
            if (context.Request.HttpMethod != "POST")
            {
                WriteErrorResponse(context, 405, "Method not allowed");
                return;
            }
            string? contentType = context.Request.ContentType;
            if (string.IsNullOrEmpty(contentType) ||
                !contentType.StartsWith("application/json", StringComparison.OrdinalIgnoreCase))
            {
                WriteErrorResponse(context, 415, "Content-Type must be application/json");
                return;
            }
            string? origin = context.Request.Headers["Origin"];
            if (!string.IsNullOrEmpty(origin) &&
                origin != $"http://localhost:{Port}" && origin != $"http://127.0.0.1:{Port}")
            {
                WriteErrorResponse(context, 403, "Origin not allowed");
                return;
            }
            string? host = context.Request.Headers["Host"];
            if (!string.IsNullOrEmpty(host) && host != $"localhost:{Port}" && host != $"127.0.0.1:{Port}")
            {
                WriteErrorResponse(context, 403, "Host not allowed");
                return;
            }
            if (context.Request.ContentLength64 > MaxBodyBytes)
            {
                WriteErrorResponse(context, 413, "Request body too large");
                return;
            }

            string body;
            using (var input = context.Request.InputStream)
            using (var buffer = new MemoryStream())
            {
                byte[] chunk = new byte[8192];
                while (true)
                {
                    Task<int> pending = input.ReadAsync(chunk, 0, chunk.Length);
                    if (!pending.Wait(5000))
                    {
                        WriteErrorResponse(context, 408, "Request body read timed out");
                        return;
                    }
                    int read = pending.Result;
                    if (read <= 0) break;
                    if (buffer.Length + read > MaxBodyBytes)
                    {
                        WriteErrorResponse(context, 413, "Request body too large");
                        return;
                    }
                    buffer.Write(chunk, 0, read);
                }
                body = Encoding.UTF8.GetString(buffer.ToArray());
            }

            JObject request;
            try
            {
                request = JObject.Parse(body);
            }
            catch (JsonReaderException)
            {
                WriteErrorResponse(context, 400, "Invalid JSON");
                return;
            }
            string? method = request["method"]?.ToString();
            if (string.IsNullOrWhiteSpace(method))
            {
                WriteErrorResponse(context, 400, "Missing method");
                return;
            }
            string? version = request["jsonrpc"]?.ToString();
            if (!string.IsNullOrEmpty(version) && version != "2.0")
            {
                WriteErrorResponse(context, 400, "Unsupported JSON-RPC version");
                return;
            }
            JToken? paramsToken = request["params"];
            if (paramsToken != null && paramsToken.Type != JTokenType.Object)
            {
                WriteErrorResponse(context, 400, "params must be an object");
                return;
            }

#if DEBUG
            Log.Message($"[SmartRim] Dispatching: {method}");
#endif
            JObject response = RpcRegistry.Dispatch(method, paramsToken as JObject);
            response["id"] = request["id"];
            response["jsonrpc"] = "2.0";
            WriteResponse(context, response);
        }

        private static void WriteResponse(HttpListenerContext context, JObject response, int statusCode = 200)
        {
            try
            {
                byte[] buffer = Encoding.UTF8.GetBytes(response.ToString(Formatting.None));
                context.Response.StatusCode = statusCode;
                context.Response.ContentType = "application/json";
                context.Response.ContentLength64 = buffer.Length;
                Task write = context.Response.OutputStream.WriteAsync(buffer, 0, buffer.Length);
                if (!write.Wait(5000))
                {
                    context.Response.Abort();
                    return;
                }
                Task flush = context.Response.OutputStream.FlushAsync();
                if (!flush.Wait(5000)) context.Response.Abort();
            }
            catch (Exception ex)
            {
                Log.Error($"[SmartRim] WriteResponse error: {ex.Message}");
            }
            finally
            {
                try { context.Response.Close(); } catch { }
            }
        }

        private static void WriteErrorResponse(HttpListenerContext context, int code, string message)
        {
            try
            {
                var error = new JObject
                {
                    ["jsonrpc"] = "2.0",
                    ["id"] = null,
                    ["ok"] = false,
                    ["error"] = message
                };
                WriteResponse(context, error, code);
            }
            catch
            {
                try { context.Response.Abort(); } catch { }
            }
        }

        internal static void EnqueueMainThreadAction(Action action)
        {
            MainThreadQueue.Enqueue(action);
        }
    }

    public static class RpcRegistry
    {
        private static readonly Dictionary<string, Func<JObject, JObject>> _methods =
            new Dictionary<string, Func<JObject, JObject>>();

        public static void Register(string methodName, Func<JObject, JObject> handler)
        {
            _methods[methodName] = handler;
        }

        public static JObject Dispatch(string? method, JObject? @params)
        {
            if (string.IsNullOrEmpty(method))
                return ErrorResponse("Missing method");
            if (_methods.TryGetValue(method, out var handler))
            {
                try
                {
                    return handler(@params ?? new JObject());
                }
                catch (Exception ex)
                {
                    return ErrorResponse(ex.Message);
                }
            }
            return ErrorResponse($"Method not found: {method}");
        }

        public static JObject SuccessResponse(object? result = null)
        {
            var response = new JObject { ["ok"] = true };
            if (result != null)
                response["result"] = JToken.FromObject(result);
            return response;
        }

        public static JObject ErrorResponse(string message)
        {
            return new JObject { ["ok"] = false, ["error"] = message };
        }

        public static IEnumerable<string> GetRegisteredMethods()
        {
            return _methods.Keys;
        }
    }
}

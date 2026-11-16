import { useState, useEffect, useCallback } from "react";
import { HeaderActions } from "./components/StatusBar";
import { Sidebar } from "./components/Sidebar";
import { LibraryTab, ModelSelector } from "./components/ModelSelector";
import { StartScreen } from "./components/StartScreen";
import { ChatInterface } from "./components/ChatInterface";
import { PromptInput } from "./components/PromptInput";
import { ErrorBanner } from "./components/ErrorBanner";
import { SettingsModal } from "./components/SettingsModal";
import { AgentBar } from "./components/AgentBar";
import { TaskPanel } from "./components/TaskPanel";
import { AGENT_CONTEXT, groupAgentMessages, tasksFromMessages } from "./services/agent";
import { isDesktop } from "./services/connection";
import { chooseWorkspaceFolder } from "./services/desktop";
import { setWebAllowed, webAllowed } from "./services/webPref";
import { useHardware } from "./hooks/useHardware";
import { useChatStream } from "./hooks/useChatStream";
import {
  bootstrapAuth,
  fetchEngineStatus,
  fetchConversations,
  fetchConversation,
  createConversation,
  updateConversation,
  deleteConversation,
  fetchProfiles,
  fetchSettings,
  approveAgentChange,
  fetchAgentChanges,
  undoAgentChange,
  loadModel,
} from "./services/api";
import {
  AgentChange,
  TaskItem,
  AppSettings,
  AssistantProfile,
  ConversationSummary,
  EngineStatus,
} from "./types";

export default function App() {
  const { telemetry } = useHardware(2000);
  const [engineStatus, setEngineStatus] = useState<EngineStatus | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Conversations & UI Navigation State
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(max-width: 860px)").matches
  );

  // A narrow window starts with the sidebar tucked away (it can still be opened by hand).
  useEffect(() => {
    const query = window.matchMedia("(max-width: 860px)");
    const onChange = (e: MediaQueryListEvent) => {
      if (e.matches) setIsSidebarCollapsed(true);
    };
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [libraryTab, setLibraryTab] = useState<LibraryTab | null>(null);
  const [externalPrompt, setExternalPrompt] = useState<string | undefined>();

  // Agent mode of the open chat (saved per conversation; a new chat starts with it off)
  const [agentEnabled, setAgentEnabled] = useState(false);
  const [workspace, setWorkspace] = useState<string | null>(null);
  const [terminalEnabled, setTerminalEnabled] = useState(false);
  const [webEnabled, setWebEnabled] = useState(() => webAllowed());
  const [webConsented, setWebConsented] = useState(() => webAllowed());
  const [savedTasks, setSavedTasks] = useState<TaskItem[]>([]); // the agent's task list as stored with the chat
  // Chats where the user chose "Approve all" (kept for this session only, never saved).
  const [autoApproveChats, setAutoApproveChats] = useState<Record<string, boolean>>({});
  // Web works in an ordinary chat too: the model gets only the web tools (plus time and calculator) and decides itself.
  const agentOptions = agentEnabled || webEnabled ? { workspace: agentEnabled ? workspace : null, terminal: agentEnabled && terminalEnabled && Boolean(workspace), web: webEnabled, autoApprove: Boolean(activeConversationId && autoApproveChats[activeConversationId]) } : null;
  // File changes agent mode made in this chat, by tool call id (for Undo)
  const [agentChanges, setAgentChanges] = useState<Record<string, AgentChange>>({});

  const loadAgentChanges = useCallback(async (conversationId: string | null) => {
    if (!conversationId) {
      setAgentChanges({});
      return;
    }
    try {
      const list = await fetchAgentChanges(conversationId);
      setAgentChanges(Object.fromEntries(list.map((c) => [c.call_id, c])));
    } catch (err) {
      console.warn("Could not load file changes:", err);
      setAgentChanges({});
    }
  }, []);

  // Profiles and Settings
  const [profiles, setProfiles] = useState<AssistantProfile[]>([]);
  const [activeProfile, setActiveProfile] = useState<AssistantProfile | null>(null);
  const [appSettings, setAppSettings] = useState<AppSettings>({
    temperature: 0.7,
    top_p: 0.9,
    top_k: 40,
    repeat_penalty: 1.1,
    max_tokens: 2048,
    context_size: 4096,
    default_profile: "default",
    custom_system_prompt: "",
    thinking: "auto",
  });

  const {
    messages,
    setMessages,
    isGenerating,
    streamError,
    tokensPerSec,
    sendMessage,
    regenerateResponse,
    editAndResendMessage,
    stopStream,
  } = useChatStream();

  const loadConversationsList = useCallback(async () => {
    try {
      const list = await fetchConversations();
      setConversations(list);
      return list;
    } catch (err) {
      console.warn("Could not load conversations:", err);
      return [];
    }
  }, []);

  // Initial Bootstrap & Polling
  useEffect(() => {
    bootstrapAuth();

    fetchEngineStatus()
      .then(setEngineStatus)
      .catch((err) => console.debug("Status check notice:", err));

    const statusInterval = setInterval(() => {
      fetchEngineStatus()
        .then(setEngineStatus)
        .catch(() => {});
    }, 2500);

    // Load initial profiles & settings
    fetchProfiles()
      .then((profs) => {
        setProfiles(profs);
        if (profs.length > 0) {
          const def = profs.find((p) => p.id === "default") || profs[0];
          setActiveProfile(def);
        }
      })
      .catch((err) => console.warn("Could not load profiles:", err));

    fetchSettings()
      .then(setAppSettings)
      .catch((err) => console.warn("Could not load settings:", err));

    loadConversationsList().then((list) => {
      if (list.length > 0 && !activeConversationId) {
        // Automatically open the most recent conversation
        handleSelectConversation(list[0].id);
      }
    });

    return () => clearInterval(statusInterval);
  }, [loadConversationsList]);

  // Refresh conversation list after generation finishes to update titles and previews
  useEffect(() => {
    if (!isGenerating && activeConversationId) {
      loadConversationsList();
      loadAgentChanges(activeConversationId);
    }
  }, [isGenerating, activeConversationId, loadConversationsList, loadAgentChanges]);

  const handleSelectConversation = async (id: string) => {
    try {
      setActiveConversationId(id);
      const detail = await fetchConversation(id);
      setMessages(groupAgentMessages(detail.messages));
      setAgentEnabled(Boolean(detail.agent_enabled));
      setWorkspace(detail.workspace ?? null);
      setTerminalEnabled(Boolean(detail.terminal_enabled));
      setWebEnabled(Boolean(detail.web_enabled));
      setSavedTasks(detail.tasks ?? []);
      // If conversation has a custom profile or system prompt, match profile
      if (detail.profile_id) {
        const matchingProfile = profiles.find((p) => p.id === detail.profile_id);
        if (matchingProfile) {
          setActiveProfile(matchingProfile);
        }
      }
    } catch (err) {
      console.error("Error selecting conversation:", err);
    }
  };

  const handleNewConversation = async () => {
    try {
      const created = await createConversation({
        title: "New Chat",
        model: engineStatus?.model_name || "local-model",
        system_prompt: activeProfile?.system_prompt || "",
        profile_id: activeProfile?.id || "default",
        web_enabled: webAllowed(),
      });
      setConversations((prev) => [created, ...prev]);
      setActiveConversationId(created.id);
      setMessages([]);
      setAgentEnabled(false);
      setWorkspace(null);
      setTerminalEnabled(false);
      setWebEnabled(webAllowed());
      setSavedTasks([]);
    } catch (err) {
      console.error("Failed to create new conversation:", err);
    }
  };

  /** Save agent mode / workspace on the open chat (or keep them for the chat the next send creates). */
  const saveAgentSettings = async (change: { agent_enabled?: boolean; workspace?: string; terminal_enabled?: boolean; web_enabled?: boolean }) => {
    if (!activeConversationId) return true;
    try {
      await updateConversation(activeConversationId, change);
      return true;
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Could not save agent settings");
      return false;
    }
  };

  const handleApproveChange = async (callId: string, approved: boolean, approveAll = false) => {
    try {
      await approveAgentChange(callId, approved, approveAll);
      if (approveAll && approved && activeConversationId) {
        setAutoApproveChats((prev) => ({ ...prev, [activeConversationId]: true }));
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Could not send your answer");
    }
  };

  const handleUndoChange = async (callId: string) => {
    if (!activeConversationId) return;
    try {
      await undoAgentChange(activeConversationId, callId);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Could not undo the change");
    }
    await loadAgentChanges(activeConversationId);
  };

  const handleToggleAgent = async (enabled: boolean) => {
    if (await saveAgentSettings({ agent_enabled: enabled })) setAgentEnabled(enabled);
  };

  const handleReloadBigger = async () => {
    const name = engineStatus?.model_name;
    if (!name) return;
    setErrorMessage(null);
    try {
      setEngineStatus(await loadModel(name, 99, AGENT_CONTEXT));
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : "Could not reload the model with a larger context");
    }
  };

  const handleToggleTerminal = async (enabled: boolean) => {
    if (await saveAgentSettings({ terminal_enabled: enabled })) setTerminalEnabled(enabled);
  };

  const handleToggleWeb = async (enabled: boolean) => {
    if (await saveAgentSettings({ web_enabled: enabled })) {
      setWebEnabled(enabled);
      if (enabled) {
        setWebAllowed(true); // asked once; new chats then start with Web on
        setWebConsented(true);
      }
    }
  };

  const handleChooseWorkspace = async () => {
    let folder: string | null = null;
    try {
      folder = isDesktop
        ? await chooseWorkspaceFolder()
        : window.prompt("Workspace folder for agent mode (full path, e.g. C:\\Users\\you\\Documents\\notes):", workspace ?? "");
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : String(err));
      return;
    }
    if (!folder?.trim()) return;
    if (await saveAgentSettings({ workspace: folder.trim() })) setWorkspace(folder.trim());
  };

  const handleClearWorkspace = async () => {
    if (await saveAgentSettings({ workspace: "" })) setWorkspace(null);
  };

  const handleRenameConversation = async (id: string, newTitle: string) => {
    try {
      const updated = await updateConversation(id, { title: newTitle });
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, title: updated.title } : c))
      );
    } catch (err) {
      console.error("Failed to rename conversation:", err);
    }
  };

  const handleDeleteConversation = async (id: string) => {
    try {
      await deleteConversation(id);
      const remaining = conversations.filter((c) => c.id !== id);
      setConversations(remaining);
      if (activeConversationId === id) {
        if (remaining.length > 0) {
          handleSelectConversation(remaining[0].id);
        } else {
          setActiveConversationId(null);
          setMessages([]);
        }
      }
    } catch (err) {
      console.error("Failed to delete conversation:", err);
    }
  };

  const handleSendPrompt = async (prompt: string) => {
    let targetConvId = activeConversationId;
    if (!targetConvId) {
      // Auto-create conversation on first send if none selected
      const created = await createConversation({
        title: prompt.length > 35 ? prompt.slice(0, 32) + "..." : prompt,
        model: engineStatus?.model_name || "local-model",
        system_prompt: activeProfile?.system_prompt || "",
        profile_id: activeProfile?.id || "default",
        agent_enabled: agentEnabled,
        workspace,
        terminal_enabled: terminalEnabled && Boolean(workspace),
        web_enabled: webEnabled,
      });
      setConversations((prev) => [created, ...prev]);
      setActiveConversationId(created.id);
      targetConvId = created.id;
    }

    const effectiveSystemPrompt =
      appSettings.custom_system_prompt.trim() || activeProfile?.system_prompt || "";

    await sendMessage(prompt, targetConvId, effectiveSystemPrompt, appSettings, agentOptions);
  };

  const handleRegenerate = async () => {
    if (!activeConversationId) return;
    await regenerateResponse(activeConversationId, appSettings, agentOptions);
  };

  const handleEditMessage = async (messageId: string, newContent: string) => {
    if (!activeConversationId) return;
    const effectiveSystemPrompt =
      appSettings.custom_system_prompt.trim() || activeProfile?.system_prompt || "";
    await editAndResendMessage(
      activeConversationId,
      messageId,
      newContent,
      effectiveSystemPrompt,
      appSettings,
      agentOptions
    );
  };

  // The newest task list the agent wrote in this chat (live while it streams), else the stored one.
  const tasks = tasksFromMessages(messages) ?? savedTasks;

  const activeError = errorMessage || streamError || engineStatus?.error_message || null;
  const isReady = engineStatus?.state === "READY";

  const composer = (
    <PromptInput
      onSend={handleSendPrompt}
      onStop={stopStream}
      isGenerating={isGenerating}
      // The engine reports GENERATING until the next status poll after a reply ends; typing is still fine then.
      disabled={!isReady && !isGenerating && engineStatus?.state !== "GENERATING"}
      placeholder={isReady || isGenerating || engineStatus?.state === "GENERATING" ? "Ask anything…" : "Load a model to start"}
      externalPrompt={externalPrompt}
      onExternalPromptConsumed={() => setExternalPrompt(undefined)}
      toolbar={
        <AgentBar
          enabled={agentEnabled}
          workspace={workspace}
          modelName={engineStatus?.model_name}
          disabled={isGenerating}
          terminal={terminalEnabled}
          onToggleTerminal={handleToggleTerminal}
          web={webEnabled}
          webConsented={webConsented}
          onToggleWeb={handleToggleWeb}
          contextSize={isReady ? engineStatus?.context_size : undefined}
          onUseBiggerContext={handleReloadBigger}
          autoApprove={Boolean(activeConversationId && autoApproveChats[activeConversationId])}
          onTurnOffAutoApprove={() => activeConversationId && setAutoApproveChats((prev) => ({ ...prev, [activeConversationId]: false }))}
          onToggle={handleToggleAgent}
          onChooseWorkspace={handleChooseWorkspace}
          onClearWorkspace={handleClearWorkspace}
        />
      }
    />
  );

  return (
    <div className="flex h-screen bg-canvas text-fg overflow-hidden">
      <Sidebar
        conversations={conversations}
        activeConversationId={activeConversationId}
        onSelectConversation={handleSelectConversation}
        onNewConversation={handleNewConversation}
        onRenameConversation={handleRenameConversation}
        onDeleteConversation={handleDeleteConversation}
        isCollapsed={isSidebarCollapsed}
        onToggleCollapse={() => setIsSidebarCollapsed(!isSidebarCollapsed)}
        telemetry={telemetry}
        engineStatus={engineStatus}
        tokensPerSec={tokensPerSec}
      />

      <div className="flex-1 min-w-0">
        <div className="h-full bg-canvas flex flex-col overflow-hidden relative">
          <ModelSelector
            engineStatus={engineStatus}
            onStatusChange={setEngineStatus}
            onError={setErrorMessage}
            libraryTab={libraryTab}
            onLibraryTabChange={setLibraryTab}
            trailing={
              <HeaderActions
                activeProfile={activeProfile}
                profiles={profiles}
                onSelectProfile={setActiveProfile}
                onOpenSettings={() => setIsSettingsOpen(true)}
              />
            }
          />
          <ErrorBanner error={activeError} onDismiss={() => setErrorMessage(null)} />

          <main className="flex-1 flex flex-col min-h-0">
            {messages.length === 0 ? (
              <StartScreen
                modelName={isReady || isGenerating ? engineStatus?.model_name : null}
                agentEnabled={agentEnabled}
                onQuickPrompt={setExternalPrompt}
                onEnableAgent={() => handleToggleAgent(true)}
                onOpenLibrary={setLibraryTab}
              />
            ) : (
              <ChatInterface
                messages={messages}
                isGenerating={isGenerating}
                onRegenerate={handleRegenerate}
                onEditMessage={handleEditMessage}
                activeModelName={engineStatus?.model_name}
                agentChanges={agentChanges}
                onApproveChange={handleApproveChange}
                onUndoChange={handleUndoChange}
                onContinue={() => handleSendPrompt("Continue where you left off.")}
              />
            )}
            {/* One prompt box for the whole session, so sending the first message doesn't rebuild it. */}
            <div className="shrink-0 px-6 pb-5 pt-2">
              <div className="max-w-3xl mx-auto">
                {agentEnabled && <TaskPanel tasks={tasks} working={isGenerating} />}
                {composer}
              </div>
            </div>
          </main>
        </div>
      </div>

      <SettingsModal
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
        onSettingsSaved={(newCfg) => setAppSettings(newCfg)}
      />
    </div>
  );
}

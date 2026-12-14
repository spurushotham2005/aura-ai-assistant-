import React, { useEffect, useRef } from 'react';
import { MessageBubble } from './MessageBubble';

export function MessageList({
  messages,
  agentMap,
  isStreaming,
  speakingMessageId,
  synthesisSupported,
  voiceEnabled,
  onSpeakMessage,
  onStopSpeaking,
  onStopGenerating,
  onRegenerateImage,
}) {
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: isStreaming ? 'auto' : 'smooth' });
  }, [messages, isStreaming]);

  return (
    <div className="aura-messages-scroll">
      {messages.map((msg, idx) => {
        const streamingLast = isStreaming && idx === messages.length - 1 && msg.role === 'assistant';
        return (
          <MessageBubble
            key={msg.id}
            message={msg}
            agentMap={agentMap}
            isStreaming={streamingLast}
            isSpeakingThis={speakingMessageId === msg.id}
            synthesisSupported={synthesisSupported}
            voiceEnabled={voiceEnabled}
            onSpeakMessage={onSpeakMessage}
            onStopSpeaking={onStopSpeaking}
            onStopGenerating={streamingLast ? onStopGenerating : undefined}
            onRegenerateImage={onRegenerateImage}
          />
        );
      })}
      <div ref={bottomRef} />
    </div>
  );
}
